"""
Tests for chatdash core app
"""
import base64
import hashlib
import hmac
import json
import time
import uuid
from datetime import datetime, timezone as dt_timezone
from io import BytesIO, StringIO
from urllib.parse import parse_qs, urlparse
from unittest.mock import Mock, patch
from django.contrib.admin.sites import AdminSite
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, Client, SimpleTestCase, override_settings
from django.utils import timezone
from django.contrib.auth.models import User
from .models import BotConfig, BotDocument, Conversation, Message, ApiToken, CompanyIntent, Customer
from .admin_models import AuditLog, Company, UserRole, ExternalIntegration
from .external_integrations import test_external_integration_connection
from .facebook_admin import FacebookPageAdmin
from .facebook_models import FacebookPage
from .facebook_oauth import FacebookOAuthClient, facebook_graph_url
from .sales_models import SalesCustomer, SalesLead
from .zalo_models import ZaloOfficialAccount
from . import facebook_views, zalo_views
from .integrations import send_facebook_message
from .network_security import build_flowise_prediction_url, validate_outbound_url
from .utils import format_local_datetime, generate_token, normalize_message_text_for_dedupe, parse_iso, to_iso
from .views import EXCEL_AVAILABLE, _filter_redundant_facebook_echo_messages, _get_outbound_sender_kind


class ModelTests(TestCase):
    """Test models"""
    
    def test_create_conversation(self):
        """Test creating a conversation"""
        conv = Conversation.objects.create(
            session_id='facebook:12345',
            channel='facebook',
            user_id='12345',
            mode='bot'
        )
        self.assertEqual(conv.session_id, 'facebook:12345')
        self.assertEqual(conv.mode, 'bot')
        self.assertTrue(conv.is_active())
    
    def test_create_message(self):
        """Test creating a message"""
        msg = Message.objects.create(
            session_id='facebook:12345',
            direction='in',
            type='text',
            text='Hello'
        )
        self.assertEqual(msg.text, 'Hello')
        self.assertEqual(msg.direction, 'in')
    
    def test_create_api_token(self):
        """Test creating API token"""
        token = ApiToken.objects.create(
            name='test',
            token='test-token-123',
            is_active=True
        )
        self.assertEqual(token.name, 'test')
        self.assertTrue(token.is_active)

    def test_external_integration_flowise_config_and_headers(self):
        user = User.objects.create_user(username='integration-owner', password='secret')
        company = Company.objects.create(
            name='Integration Company',
            code='integration-company',
            slug='integration-company',
            created_by=user,
        )
        integration = ExternalIntegration.objects.create(
            company=company,
            name='Company Flowise',
            provider='flowise',
            purpose='chatbot',
            base_url='https://flowise.example.com/api/v1/prediction/',
            health_check_path='/health',
            auth_type='bearer',
            auth_secret='secret-token',
            extra_headers={'X-Tenant': 'asa'},
            config={
                'flow_id': 'flow-123',
                'request_timeout': '25',
                'allowed_hosts': 'flowise.example.com',
                'allow_private_hosts': 'false',
            },
            created_by=user,
        )

        self.assertEqual(integration.health_check_url(), 'https://flowise.example.com/api/v1/prediction/health')
        self.assertEqual(integration.auth_headers()['Authorization'], 'Bearer secret-token')
        self.assertEqual(integration.auth_headers()['X-Tenant'], 'asa')

        cfg = integration.flowise_config()
        self.assertEqual(cfg['api_base'], 'https://flowise.example.com/api/v1/prediction/')
        self.assertEqual(cfg['flow_id'], 'flow-123')
        self.assertEqual(cfg['api_token'], 'secret-token')
        self.assertEqual(cfg['request_timeout'], 25)
        self.assertEqual(cfg['allowed_hosts'], ['flowise.example.com'])
        self.assertFalse(cfg['allow_private_hosts'])

    def test_external_integration_connection_test_persists_status(self):
        user = User.objects.create_user(username='integration-tester', password='secret')
        company = Company.objects.create(
            name='Integration Test Company',
            code='integration-test-company',
            slug='integration-test-company',
            created_by=user,
        )
        integration = ExternalIntegration.objects.create(
            company=company,
            name='CRM API',
            provider='crm',
            purpose='customer_sync',
            base_url='https://crm.example.com',
            health_check_path='/health',
            config={'allowed_hosts': ['crm.example.com']},
        )
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.text = 'ok'

        with patch('core.external_integrations.validate_outbound_url', return_value=(True, '')):
            with patch('core.external_integrations.requests.request', return_value=mock_response) as mock_request:
                result = test_external_integration_connection(integration)

        self.assertTrue(result['ok'])
        self.assertEqual(mock_request.call_args.kwargs['url'], 'https://crm.example.com/health')
        integration.refresh_from_db()
        self.assertEqual(integration.status, 'ok')
        self.assertEqual(integration.last_status_code, 200)


class PublicPolicyPageTests(TestCase):
    """Public policy pages required for Meta App Review."""

    @property
    def app_name(self):
        """Đọc tên sản phẩm từ settings để đổi thương hiệu không làm đỏ test."""
        from django.conf import settings

        return getattr(settings, 'APP_PUBLIC_NAME', 'ARARBOT')

    def test_privacy_policy_is_public(self):
        response = self.client.get('/privacy-policy/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'{self.app_name} Privacy Policy')
        self.assertContains(response, 'Facebook Page')
        self.assertContains(response, 'Data Deletion')

    def test_short_privacy_url_is_public(self):
        response = self.client.get('/privacy/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'{self.app_name} Privacy Policy')

    def test_terms_of_service_is_public(self):
        response = self.client.get('/terms/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'{self.app_name} Terms of Service')
        self.assertContains(response, 'Privacy Policy')
        self.assertContains(response, 'Data Deletion')

    def test_data_deletion_instructions_are_public(self):
        response = self.client.get('/data-deletion/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Data Deletion Instructions')
        self.assertContains(response, 'Apps and Websites')


class ApiTests(TestCase):
    """Test REST API endpoints"""
    
    def setUp(self):
        """Set up test client and token"""
        self.client = Client()
        token_value = f'test-token-{uuid.uuid4()}'
        self.token = ApiToken.objects.create(
            name='test',
            token=token_value,
            is_active=True
        )
        self.headers = {'HTTP_AUTHORIZATION': f'Bearer {self.token.token}'}
    
    def test_inbound_creates_conversation_and_message(self):
        """Test /api_dashboard/inbound creates conversation and message"""
        payload = {
            'channel': 'facebook',
            'user_id': '12345',
            'session_id': 'facebook:12345',
            'message': {
                'type': 'text',
                'text': 'Hello',
                'attachments': []
            },
            'timestamp': 1731234567000,
            'raw': {}
        }
        
        response = self.client.post(
            '/api_dashboard/inbound/',
            data=json.dumps(payload),
            content_type='application/json',
            **self.headers
        )
        
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['session_id'], 'facebook:12345')
        
        # Check conversation created
        conv = Conversation.objects.get(session_id='facebook:12345')
        self.assertEqual(conv.channel, 'facebook')
        
        # Check message created
        msg = Message.objects.get(session_id='facebook:12345')
        self.assertEqual(msg.text, 'Hello')
        self.assertEqual(msg.direction, 'in')
    
    def test_mode_change(self):
        """Test /api_dashboard/mode changes conversation mode"""
        # Create conversation
        Conversation.objects.create(
            session_id='facebook:12345',
            channel='facebook',
            user_id='12345',
            mode='bot'
        )
        
        payload = {
            'session_id': 'facebook:12345',
            'mode': 'human'
        }
        
        response = self.client.post(
            '/api_dashboard/mode/',
            data=json.dumps(payload),
            content_type='application/json',
            **self.headers
        )
        
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['mode'], 'human')
        
        # Check mode changed
        conv = Conversation.objects.get(session_id='facebook:12345')
        self.assertEqual(conv.mode, 'human')

    def test_mode_change_allows_authenticated_session_with_csrf(self):
        """Dashboard UI can switch mode without a bearer token when session + CSRF are valid."""
        conversation = Conversation.objects.create(
            session_id='facebook:session-auth',
            channel='facebook',
            user_id='session-auth',
            mode='bot'
        )
        user = User.objects.create_user(
            username='session-agent',
            password='StrongPass123!'
        )
        company = Company.objects.create(name='Api Co', code='APICO', slug='apico')
        UserRole.objects.create(user=user, company=company, role='admin')
        conversation.company = company
        conversation.save(update_fields=['company'])
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(user)
        csrf_client.get(f'/c/{conversation.session_id}')
        csrf_token = csrf_client.cookies['csrftoken'].value

        response = csrf_client.post(
            '/api_dashboard/mode/',
            data=json.dumps({
                'session_id': conversation.session_id,
                'mode': 'human',
            }),
            content_type='application/json',
            HTTP_X_CSRFTOKEN=csrf_token,
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['ok'])
        conversation.refresh_from_db()
        self.assertEqual(conversation.mode, 'human')

    def test_mode_change_rejects_authenticated_session_without_csrf(self):
        """Session fallback still requires CSRF for unsafe methods."""
        conversation = Conversation.objects.create(
            session_id='facebook:no-csrf',
            channel='facebook',
            user_id='no-csrf',
            mode='bot'
        )
        user = User.objects.create_user(
            username='no-csrf-agent',
            password='StrongPass123!'
        )
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(user)

        response = csrf_client.post(
            '/api_dashboard/mode/',
            data=json.dumps({
                'session_id': conversation.session_id,
                'mode': 'human',
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 403)
        conversation.refresh_from_db()
        self.assertEqual(conversation.mode, 'bot')

    def test_get_messages_with_since_filter(self):
        """Test /api_dashboard/messages with since parameter"""
        session_id = 'facebook:12345'
        
        # Create conversation
        Conversation.objects.create(
            session_id=session_id,
            channel='facebook',
            user_id='12345'
        )
        
        # Create messages with different timestamps
        now = timezone.now()
        old_msg = Message.objects.create(
            session_id=session_id,
            direction='in',
            type='text',
            text='Old message',
            ts=now - timezone.timedelta(hours=1)
        )
        
        new_msg = Message.objects.create(
            session_id=session_id,
            direction='in',
            type='text',
            text='New message',
            ts=now
        )
        
        # Query without since - should get both
        response = self.client.get(
            f'/api_dashboard/messages/?session_id={session_id}',
            **self.headers
        )
        
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(len(data['messages']), 2)
        
        # Query with since - should get only new message
        since_time = to_iso(now - timezone.timedelta(minutes=30))
        response = self.client.get(
            f'/api_dashboard/messages/?session_id={session_id}&since={since_time}',
            **self.headers
        )
        
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(len(data['messages']), 1)
        self.assertEqual(data['messages'][0]['text'], 'New message')

    def test_get_messages_hides_duplicate_facebook_graph_outbound_copy(self):
        session_id = 'facebook:graph-dup'
        Conversation.objects.create(
            session_id=session_id,
            channel='facebook',
            user_id='graph-dup',
        )

        sent_at = timezone.now()
        Message.objects.create(
            session_id=session_id,
            direction='out',
            type='text',
            text='Xiaomi REDMI Note 15 Pro',
            raw={'source': 'flowise-bot', 'fb_message_id': 'fb-mid-1'},
            ts=sent_at,
        )
        Message.objects.create(
            session_id=session_id,
            direction='out',
            type='text',
            text='Xiaomi REDMI Note\u202f15\u202fPro',
            raw={'source': 'facebook-graph', 'id': 'graph-mid-1'},
            ts=sent_at + timezone.timedelta(seconds=1),
        )

        response = self.client.get(
            f'/api_dashboard/messages/?session_id={session_id}',
            **self.headers
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(len(data['messages']), 1)
        self.assertEqual(data['messages'][0]['raw']['source'], 'flowise-bot')

    def test_get_messages_excludes_hidden_duplicate_rows(self):
        session_id = 'facebook:hidden-dup'
        Conversation.objects.create(
            session_id=session_id,
            channel='facebook',
            user_id='hidden-dup',
        )

        Message.objects.create(
            session_id=session_id,
            direction='out',
            type='text',
            text='Visible bot reply',
            raw={'source': 'flowise-bot'},
            ts=timezone.now(),
        )
        Message.objects.create(
            session_id=session_id,
            direction='out',
            type='text',
            text='This row should stay hidden',
            raw={'source': 'facebook-graph', 'hidden_duplicate': True},
            ts=timezone.now() + timezone.timedelta(seconds=1),
        )

        response = self.client.get(
            f'/api_dashboard/messages/?session_id={session_id}',
            **self.headers
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(len(data['messages']), 1)
        self.assertEqual(data['messages'][0]['text'], 'Visible bot reply')

    def test_send_facebook_message_returns_clear_error_after_24h_window(self):
        session_id = 'facebook:window-expired'
        Conversation.objects.create(
            session_id=session_id,
            channel='facebook',
            user_id='window-user',
            mode='human',
            metadata={'page_id': '627837993971505'},
        )
        Message.objects.create(
            session_id=session_id,
            direction='in',
            type='text',
            text='Khách nhắn từ lâu',
            ts=timezone.now() - timezone.timedelta(hours=30),
        )

        response = self.client.post(
            '/api_dashboard/send/',
            data=json.dumps({
                'session_id': session_id,
                'text': 'Em hỗ trợ tiếp ạ',
            }),
            content_type='application/json',
            **self.headers
        )

        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertFalse(data['ok'])
        self.assertIn('quá 24 giờ', data['error'])
        self.assertIn('hours_since_last_customer_message', data['details'])
    
    def test_unauthorized_access(self):
        """Test API without token returns 401"""
        response = self.client.post('/api_dashboard/inbound/')
        self.assertEqual(response.status_code, 401)
    
    def test_invalid_token(self):
        """Test API with invalid token returns 401"""
        response = self.client.post(
            '/api_dashboard/inbound/',
            HTTP_AUTHORIZATION='Bearer invalid-token'
        )
        self.assertEqual(response.status_code, 401)


class UtilsTests(TestCase):
    """Test utility functions"""
    
    def test_generate_token(self):
        """Test token generation"""
        token1 = generate_token()
        token2 = generate_token()
        
        self.assertNotEqual(token1, token2)
        self.assertTrue(len(token1) > 0)
    
    def test_parse_iso(self):
        """Test ISO datetime parsing"""
        iso_string = '2024-01-01T00:00:00Z'
        dt = parse_iso(iso_string)

        self.assertIsNotNone(dt)
        self.assertEqual(dt.year, 2024)

    def test_render_message_content_shows_image_attachment(self):
        from types import SimpleNamespace
        from .templatetags.chat_filters import render_message_content

        message = SimpleNamespace(
            text='[Image]',
            attachments=[
                {
                    'type': 'image',
                    'payload': {'url': 'https://example.com/customer-photo.jpg'},
                }
            ],
        )

        html = str(render_message_content(message))

        self.assertIn('<img', html)
        self.assertIn('https://example.com/customer-photo.jpg', html)
        self.assertNotIn('[Image]', html)

    @override_settings(TIME_ZONE='Asia/Ho_Chi_Minh')
    def test_format_local_datetime_converts_utc_to_hcm(self):
        dt = datetime(2026, 3, 27, 14, 30, tzinfo=dt_timezone.utc)
        self.assertEqual(format_local_datetime(dt), '27/03/2026 21:30')

    @override_settings(TIME_ZONE='Asia/Ho_Chi_Minh')
    def test_format_local_datetime_keeps_naive_hcm_clock(self):
        dt = datetime(2026, 3, 27, 21, 30)
        self.assertEqual(format_local_datetime(dt), '27/03/2026 21:30')
    
    def test_to_iso(self):
        """Test datetime to ISO conversion"""
        dt = timezone.now()
        iso_string = to_iso(dt)
        
        self.assertIsNotNone(iso_string)
        self.assertIn('T', iso_string)

    def test_normalize_message_text_for_dedupe_normalizes_unicode_spaces(self):
        raw = "iPhone\u202f13\u00a0128GB\nSamsung\u2007Galaxy S23"
        self.assertEqual(
            normalize_message_text_for_dedupe(raw),
            'iphone 13 128gb samsung galaxy s23'
        )


class ViewTests(TestCase):
    """Test page views"""
    
    def setUp(self):
        """Set up test data"""
        self.client = Client()
        self.user = User.objects.create_user(username='tester', password='StrongTestPass123!')
        self.company = Company.objects.create(name='View Co', code='VIEWCO', slug='viewco')
        UserRole.objects.create(user=self.user, company=self.company, role='admin')
        
        # Create test conversation
        self.conv = Conversation.objects.create(
            company=self.company,
            session_id='facebook:12345',
            channel='facebook',
            user_id='12345',
            mode='bot'
        )
        
        Message.objects.create(
            session_id='facebook:12345',
            direction='in',
            type='text',
            text='Test message'
        )
    
    def test_root_serves_marketing_to_anonymous_not_the_console(self):
        """`/` là trang giới thiệu công khai, không phải cửa vào console.

        Trước đây route này redirect sang /login/, nên domain gốc không có nội
        dung nào để xếp hạng. Điều phải giữ: khách ẩn danh thấy trang giới thiệu,
        và không thấy một mẩu dữ liệu hội thoại nào.
        """
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, self.conv.session_id)
        self.assertNotContains(response, 'Test message')

    def test_root_sends_authenticated_users_into_their_console(self):
        self.client.force_login(self.user)
        response = self.client.get('/')
        self.assertEqual(response.status_code, 302)
        self.assertNotIn('/login/', response.url)
    
    def test_conversation_detail_loads(self):
        """Test conversation detail page loads for authenticated user"""
        self.client.force_login(self.user)
        response = self.client.get(f'/c/{self.conv.session_id}', secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.conv.session_id)
        self.assertContains(response, 'Test message')

    def test_conversation_detail_scopes_facebook_messages_by_page(self):
        conversation = Conversation.objects.create(
            company=self.company,
            session_id='facebook:shared-psid',
            channel='facebook',
            user_id='shared-psid',
            mode='bot',
            metadata={'page_id': 'page-a', 'page_name': 'Page A', 'user_name': 'Scoped Customer'},
            last_message_at=timezone.now(),
        )
        Conversation.objects.create(
            company=self.company,
            session_id='facebook:other-psid',
            channel='facebook',
            user_id='other-psid',
            mode='bot',
            metadata={'page_id': 'page-b', 'page_name': 'Page B', 'user_name': 'Other Customer'},
            last_message_at=timezone.now(),
        )
        Message.objects.create(
            session_id=conversation.session_id,
            direction='in',
            type='text',
            text='Current page message',
            raw={'page_id': 'page-a'},
            ts=timezone.now(),
        )
        Message.objects.create(
            session_id=conversation.session_id,
            direction='in',
            type='text',
            text='Other page same psid message',
            raw={'page_id': 'page-b'},
            ts=timezone.now(),
        )
        Message.objects.create(
            session_id='facebook:other-psid',
            direction='in',
            type='text',
            text='Other recent conversation message',
            raw={'page_id': 'page-b'},
            ts=timezone.now(),
        )
        self.client.force_login(self.user)

        response = self.client.get(f'/c/{conversation.session_id}', secure=True)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Current page message')
        self.assertNotContains(response, 'Other page same psid message')
        self.assertNotContains(response, 'Other recent conversation message')
    
    def test_root_query_string_does_not_leak_console_data(self):
        """`/?q=...` giờ chỉ là trang giới thiệu — không được thành ô tìm kiếm hội thoại."""
        response = self.client.get('/?q=facebook')
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, self.conv.session_id)

    def test_statistics_uses_scope_filters_for_cards_and_table(self):
        self.client.force_login(self.user)

        now = timezone.now()
        in_scope_with_phone = Conversation.objects.create(
            company=self.company,
            session_id='facebook:stats-phone',
            channel='facebook',
            user_id='stats-phone',
            mode='bot',
            created_at=now - timezone.timedelta(days=1),
            last_message_at=now - timezone.timedelta(hours=1),
            metadata={'customer_phone': '0912345678', 'customer_name': 'Khach Co SDT'},
        )
        Message.objects.create(
            session_id=in_scope_with_phone.session_id,
            direction='in',
            type='text',
            text='Xin bao gia',
            ts=now - timezone.timedelta(hours=1),
        )
        Customer.objects.create(
            conversation=in_scope_with_phone,
            name='Khach Co SDT',
            phone='0912345678',
        )

        in_scope_without_phone = Conversation.objects.create(
            company=self.company,
            session_id='zalo:stats-no-phone',
            channel='zalo',
            user_id='stats-no-phone',
            mode='human',
            created_at=now - timezone.timedelta(days=2),
            last_message_at=now - timezone.timedelta(hours=2),
            metadata={'customer_name': 'Khach Chua SDT'},
        )
        Message.objects.create(
            session_id=in_scope_without_phone.session_id,
            direction='in',
            type='text',
            text='Can tu van',
            ts=now - timezone.timedelta(hours=2),
        )
        Customer.objects.create(
            conversation=in_scope_without_phone,
            name='Khach Chua SDT',
        )

        out_of_scope = Conversation.objects.create(
            company=self.company,
            session_id='web:stats-old',
            channel='web',
            user_id='stats-old',
            mode='bot',
            last_message_at=now - timezone.timedelta(days=30),
            metadata={'customer_phone': '0988888888', 'customer_name': 'Khach Cu'},
        )
        Message.objects.create(
            session_id=out_of_scope.session_id,
            direction='in',
            type='text',
            text='Tin nhan cu',
            ts=now - timezone.timedelta(days=30),
        )
        Customer.objects.create(
            conversation=out_of_scope,
            name='Khach Cu',
            phone='0988888888',
        )

        response = self.client.get('/statistics/', {'days': 7, 'has_phone': 'yes'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_conversations'], 1)
        self.assertEqual(response.context['total_messages'], 1)
        self.assertEqual(response.context['mode_stats']['bot'], 1)
        self.assertEqual(response.context['mode_stats']['human'], 0)
        self.assertEqual(response.context['customer_channel_stats']['facebook'], 1)
        self.assertEqual(response.context['customer_channel_stats']['zalo'], 0)
        self.assertEqual(response.context['contact_summary']['with_phone_count'], 1)
        self.assertEqual(response.context['contact_summary']['pending_phone_count'], 0)
        self.assertEqual(len(response.context['recent_conversations']), 1)
        self.assertEqual(
            response.context['recent_conversations'][0]['session_id'],
            in_scope_with_phone.session_id,
        )

    def test_statistics_renders_manual_sync_control_without_auto_sync(self):
        self.client.force_login(self.user)

        response = self.client.get('/statistics/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="statisticsSyncBtn"')
        self.assertContains(response, 'data-sync-url="/facebook/sync-conversations/"')
        self.assertContains(response, 'statistics-ui2.js')
        self.assertContains(response, 'id="statisticsSyncStatus"')
        self.assertNotContains(response, 'setTimeout(autoSyncProfiles')
        self.assertNotContains(response, "fetch('/facebook/sync-profiles/?force=false'")

    def test_statistics_has_phone_filter_uses_customer_profile_phone(self):
        self.client.force_login(self.user)

        conv = Conversation.objects.create(
            company=self.company,
            session_id='facebook:profile-phone-only',
            channel='facebook',
            user_id='profile-phone-only',
            mode='bot',
            metadata={'customer_name': 'Khach tu customer profile'},
        )
        Message.objects.create(
            session_id=conv.session_id,
            direction='in',
            type='text',
            text='Xin tu van them',
            ts=timezone.now(),
        )
        Customer.objects.create(
            conversation=conv,
            name='Khach tu customer profile',
            phone='0909888777',
        )

        response = self.client.get('/statistics/', {'days': 7, 'has_phone': 'yes'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_conversations'], 1)
        self.assertEqual(response.context['recent_conversations'][0]['session_id'], conv.session_id)
        self.assertEqual(response.context['recent_conversations'][0]['customer_phone'], '0909888777')

    def test_statistics_renders_utf8_vietnamese_labels(self):
        self.client.force_login(self.user)

        now = timezone.now()
        conv_with_phone = Conversation.objects.create(
            company=self.company,
            session_id='facebook:stats-vn-phone',
            channel='facebook',
            user_id='stats-vn-phone',
            mode='bot',
            last_message_at=now,
            metadata={'customer_name': '', 'customer_phone': '0911222333'},
        )
        Message.objects.create(
            session_id=conv_with_phone.session_id,
            direction='in',
            type='text',
            text='Can tu van',
            ts=now,
        )

        conv_no_phone = Conversation.objects.create(
            company=self.company,
            session_id='zalo:stats-vn-no-phone',
            channel='zalo',
            user_id='stats-vn-no-phone',
            mode='human',
            last_message_at=now - timezone.timedelta(minutes=5),
            metadata={},
        )
        Message.objects.create(
            session_id=conv_no_phone.session_id,
            direction='in',
            type='text',
            text='Xin ho tro',
            ts=now - timezone.timedelta(minutes=5),
        )

        target_date = timezone.localtime(now).date().isoformat()
        response = self.client.get(
            '/statistics/',
            {'date_from': target_date, 'date_to': target_date},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'Ngày {target_date}')
        self.assertContains(response, 'FB Khách')
        self.assertContains(response, 'Khách Zalo')
        self.assertContains(response, 'Đã có SĐT')
        self.assertContains(response, 'Chưa xin được')
        self.assertNotContains(response, 'NgÃ')
        self.assertNotContains(response, 'KhÃ')
        self.assertNotContains(response, 'ChÆ°')

    def test_export_session_uses_same_has_phone_scope(self):
        self.client.force_login(self.user)

        in_scope_with_phone = Conversation.objects.create(
            company=self.company,
            session_id='facebook:export-phone',
            channel='facebook',
            user_id='export-phone',
            metadata={'customer_name': 'Khach Export'},
        )
        Message.objects.create(
            session_id=in_scope_with_phone.session_id,
            direction='in',
            type='text',
            text='Cho xin bao gia',
            ts=timezone.now(),
        )
        Customer.objects.create(
            conversation=in_scope_with_phone,
            name='Khach Export',
            phone='0909000001',
        )

        response = self.client.get('/export-session/', {'days': 7, 'has_phone': 'yes'})

        if not EXCEL_AVAILABLE:
            self.assertEqual(response.status_code, 302)
            return

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            response['Content-Type'],
        )

        import openpyxl

        workbook = openpyxl.load_workbook(BytesIO(response.content))
        worksheet = workbook.active
        self.assertEqual(worksheet.max_row, 2)
        self.assertEqual(worksheet['A2'].value, in_scope_with_phone.user_id)
        self.assertEqual(worksheet['C2'].value, 'Khach Export')

    def test_conversation_detail_does_not_inject_active_api_token(self):
        """Authenticated conversation detail must not expose API tokens in HTML."""
        ApiToken.objects.create(
            name='ui-token',
            token='ui-token-123',
            is_active=True,
        )
        self.client.force_login(self.user)

        response = self.client.get(f'/c/{self.conv.session_id}')

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'ui-token-123')
        self.assertNotContains(response, 'BEARER_TOKEN')

    def test_conversation_detail_hides_duplicate_facebook_echo_message(self):
        duplicated_text = 'Dạ chị Thu Hường ạ, em đã ghi nhận lịch thay pin.'
        bot_message = Message.objects.create(
            session_id=self.conv.session_id,
            direction='out',
            type='text',
            text=duplicated_text,
            raw={'source': 'flowise-bot'},
            ts=timezone.now(),
        )
        echo_message = Message.objects.create(
            session_id=self.conv.session_id,
            direction='out',
            type='text',
            text='Dạ chị Thu Hường ạ, em đã ghi nhận lịch thay pin.',
            raw={'source': 'facebook-echo', 'is_echo': True},
            ts=bot_message.ts + timezone.timedelta(seconds=2),
        )

        filtered = _filter_redundant_facebook_echo_messages(
            list(Message.objects.filter(session_id=self.conv.session_id).order_by('ts'))
        )

        self.assertIn(bot_message, filtered)
        self.assertNotIn(echo_message, filtered)

    def test_conversation_detail_hides_duplicate_facebook_graph_message(self):
        duplicated_text = 'Dạ em chào anh/chị ạ. Anh/chị cần em hỗ trợ gì ạ?'
        bot_message = Message.objects.create(
            session_id=self.conv.session_id,
            direction='out',
            type='text',
            text=duplicated_text,
            raw={'source': 'flowise-bot', 'fb_message_id': 'fb-mid-graph'},
            ts=timezone.now(),
        )
        graph_message = Message.objects.create(
            session_id=self.conv.session_id,
            direction='out',
            type='text',
            text='Dạ em chào anh/chị ạ. Anh/chị cần em hỗ trợ gì ạ?',
            raw={'source': 'facebook-graph', 'id': 'graph-mid-dup'},
            ts=bot_message.ts + timezone.timedelta(seconds=3),
        )

        filtered = _filter_redundant_facebook_echo_messages(
            list(Message.objects.filter(session_id=self.conv.session_id).order_by('ts'))
        )

        self.assertIn(bot_message, filtered)
        self.assertNotIn(graph_message, filtered)

    def test_conversation_detail_excludes_hidden_duplicate_rows(self):
        self.client.force_login(self.user)
        hidden_message = Message.objects.create(
            session_id=self.conv.session_id,
            direction='out',
            type='text',
            text='Tin này phải bị ẩn',
            raw={'source': 'facebook-echo', 'hidden_duplicate': True},
            ts=timezone.now(),
        )

        response = self.client.get(f'/c/{self.conv.session_id}')

        self.assertEqual(response.status_code, 200)
        rendered_messages = list(response.context['messages'])
        self.assertNotIn(hidden_message, rendered_messages)
        self.assertEqual([msg.text for msg in rendered_messages], ['Test message'])

    def test_outbound_sender_kind_classifies_flowise_as_bot_and_echo_as_human(self):
        self.assertEqual(_get_outbound_sender_kind({'source': 'flowise-bot'}), 'bot')
        self.assertEqual(_get_outbound_sender_kind({'source': 'facebook-echo'}), 'human')
        self.assertEqual(_get_outbound_sender_kind({'source': 'agent'}), 'human')
        self.assertEqual(_get_outbound_sender_kind({}), 'bot')

    def test_company_dashboard_does_not_inject_active_api_token(self):
        """Company dashboard must rely on session/CSRF, not browser-exposed API tokens."""
        ApiToken.objects.create(
            name='dashboard-token',
            token='dashboard-token-123',
            is_active=True,
        )
        admin_user = User.objects.create_superuser(
            username='admin',
            email='admin@example.com',
            password='StrongAdminPass123!',
        )
        company = Company.objects.create(
            name='Mobile City Test',
            code='mobile-city-test',
            slug='mobile-city-test',
            created_by=admin_user,
        )
        self.client.force_login(admin_user)

        response = self.client.get(f'/{company.slug}/', secure=True)

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'dashboard-token-123')
        self.assertNotContains(response, 'BEARER_TOKEN')

    def test_company_dashboard_renders_platform_connection_actions(self):
        admin_user = User.objects.create_superuser(
            username='admin_platform_links',
            email='admin_platform_links@example.com',
            password='StrongAdminPass123!',
        )
        company = Company.objects.create(
            name='IRC Test',
            code='irc-test',
            slug='irc-test',
            created_by=admin_user,
        )
        self.client.force_login(admin_user)

        response = self.client.get(f'/{company.slug}/', secure=True)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Kết nối nền tảng')
        self.assertContains(response, f'/facebook/oauth/connect/?company_id={company.id}')
        self.assertContains(response, f'/zalo/oauth/connect/?company_id={company.id}')
        self.assertContains(response, 'Kết nối Page')
        self.assertContains(response, 'Kết nối OA')
        self.assertContains(response, 'class="channel-rail"')
        self.assertContains(response, 'data-channel-filter="facebook"')

    def test_admin_company_detail_can_create_external_integration(self):
        admin_user = User.objects.create_superuser(
            username='admin_external_integration',
            email='admin_external_integration@example.com',
            password='StrongAdminPass123!',
        )
        company = Company.objects.create(
            name='External Portal Company',
            code='external-portal-company',
            slug='external-portal-company',
            created_by=admin_user,
        )
        self.client.force_login(admin_user)

        response = self.client.post(
            f'/admin-console/companies/{company.id}/',
            data={
                'action': 'add_external_integration',
                'integration_name': 'CRM API',
                'provider': 'crm',
                'purpose': 'customer_sync',
                'base_url': 'https://crm.example.com/api',
                'health_check_path': '/health',
                'health_check_method': 'GET',
                'auth_type': 'api_key',
                'auth_key_name': 'X-API-Key',
                'auth_secret': 'crm-secret',
                'extra_headers_json': '{"X-Tenant": "asa"}',
                'config_json': '{"customer_endpoint": "/customers"}',
                'request_timeout': '12',
                'allowed_hosts': 'crm.example.com',
                'is_active': 'on',
            },
            secure=True,
        )

        self.assertEqual(response.status_code, 302)
        integration = ExternalIntegration.objects.get(company=company, name='CRM API')
        self.assertEqual(integration.provider, 'crm')
        self.assertEqual(integration.purpose, 'customer_sync')
        self.assertEqual(integration.auth_type, 'api_key')
        self.assertEqual(integration.auth_key_name, 'X-API-Key')
        self.assertEqual(integration.auth_secret, 'crm-secret')
        self.assertEqual(integration.extra_headers, {'X-Tenant': 'asa'})
        self.assertEqual(integration.config['customer_endpoint'], '/customers')
        self.assertEqual(integration.config['request_timeout'], 12)
        self.assertEqual(integration.config['allowed_hosts'], ['crm.example.com'])

    def test_company_dashboard_scopes_facebook_conversations_by_page(self):
        admin_user = User.objects.create_superuser(
            username='admin_company_scope',
            email='admin_company_scope@example.com',
            password='StrongAdminPass123!',
        )
        company_a = Company.objects.create(
            name='Company A',
            code='company-a-scope',
            slug='company-a-scope',
            created_by=admin_user,
        )
        company_b = Company.objects.create(
            name='Company B',
            code='company-b-scope',
            slug='company-b-scope',
            created_by=admin_user,
        )
        FacebookPage.objects.create(
            page_id='page-a',
            page_name='Page A',
            app_id='app-a',
            app_secret='secret-a',
            page_access_token='token-a',
            user_access_token='user-token-a',
            token_expires_at=timezone.now() + timezone.timedelta(days=30),
            status='active',
            is_active=True,
            user=admin_user,
            company=company_a,
        )
        FacebookPage.objects.create(
            page_id='page-b',
            page_name='Page B',
            app_id='app-b',
            app_secret='secret-b',
            page_access_token='token-b',
            user_access_token='user-token-b',
            token_expires_at=timezone.now() + timezone.timedelta(days=30),
            status='active',
            is_active=True,
            user=admin_user,
            company=company_b,
        )
        Conversation.objects.create(
            company=self.company,
            session_id='facebook:customer-a',
            channel='facebook',
            user_id='customer-a',
            metadata={'page_id': 'page-a', 'user_name': 'Customer A'},
            last_message_at=timezone.now(),
        )
        Conversation.objects.create(
            company=self.company,
            session_id='facebook:customer-b',
            channel='facebook',
            user_id='customer-b',
            metadata={'page_id': 'page-b', 'user_name': 'Customer B'},
            last_message_at=timezone.now(),
        )
        self.client.force_login(admin_user)

        response = self.client.get(f'/{company_a.slug}/', secure=True)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Customer A')
        self.assertNotContains(response, 'Customer B')
        self.assertEqual(response.context['channel_stats']['facebook'], 1)

    def test_company_dashboard_renders_load_more_state_for_large_result_set(self):
        admin_user = User.objects.create_superuser(
            username='admin_load_more',
            email='admin_load_more@example.com',
            password='StrongAdminPass123!',
        )
        company = Company.objects.create(
            name='Mobile City Large Set',
            code='mobile-city-large-set',
            slug='mobile-city-large-set',
            created_by=admin_user,
        )
        base_time = timezone.now()
        for idx in range(105):
            Conversation.objects.create(
                company=self.company,
                session_id=f'web:large-{idx:03d}',
                channel='web',
                user_id=f'large-{idx:03d}',
                last_message_at=base_time - timezone.timedelta(minutes=idx),
                metadata={'user_name': f'Khach {idx:03d}'},
            )

        self.client.force_login(admin_user)
        response = self.client.get(f'/{company.slug}/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="conversationsLoadMore"')
        self.assertContains(response, 'data-next-page="2"')
        self.assertContains(response, 'data-loaded-count="100"')
        self.assertContains(response, 'data-total-count="105"')

    def test_company_dashboard_load_more_endpoint_returns_next_page(self):
        admin_user = User.objects.create_superuser(
            username='admin_load_more_api',
            email='admin_load_more_api@example.com',
            password='StrongAdminPass123!',
        )
        company = Company.objects.create(
            name='Mobile City Load More API',
            code='mobile-city-load-more-api',
            slug='mobile-city-load-more-api',
            created_by=admin_user,
        )
        base_time = timezone.now()
        for idx in range(105):
            Conversation.objects.create(
                company=self.company,
                session_id=f'web:api-{idx:03d}',
                channel='web',
                user_id=f'api-{idx:03d}',
                last_message_at=base_time - timezone.timedelta(minutes=idx),
                metadata={'user_name': f'Khach API {idx:03d}'},
            )

        self.client.force_login(admin_user)
        response = self.client.get(f'/{company.slug}/conversations/', {'page': 2})

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['page'], 2)
        self.assertFalse(data['has_next'])
        self.assertIsNone(data['next_page'])
        self.assertEqual(data['loaded_count'], 5)
        self.assertEqual(data['total_count'], 105)
        self.assertIn('web:api-100', data['html'])
        self.assertIn('web:api-104', data['html'])
        self.assertNotIn('web:api-099', data['html'])


class ManagementCommandTests(TestCase):
    def test_hide_duplicate_facebook_outbound_messages_marks_legacy_duplicates(self):
        session_id = 'facebook:cleanup-dup'
        Conversation.objects.create(
            session_id=session_id,
            channel='facebook',
            user_id='cleanup-dup',
        )

        sent_at = timezone.now()
        bot_message = Message.objects.create(
            session_id=session_id,
            direction='out',
            type='text',
            text='Dạ em chào anh/chị ạ. Anh/chị cần em hỗ trợ gì ạ?',
            raw={'source': 'flowise-bot', 'fb_message_id': 'fb-origin-1'},
            ts=sent_at,
        )
        graph_message = Message.objects.create(
            session_id=session_id,
            direction='out',
            type='text',
            text='Dạ em chào anh/chị ạ. Anh/chị cần em hỗ trợ gì ạ?',
            raw={'source': 'facebook-graph', 'id': 'graph-dup-1'},
            ts=sent_at + timezone.timedelta(seconds=1),
        )
        echo_message = Message.objects.create(
            session_id=session_id,
            direction='out',
            type='text',
            text='Dạ em chào anh/chị ạ. Anh/chị cần em hỗ trợ gì ạ?',
            raw={'source': 'facebook-echo', 'is_echo': True},
            ts=sent_at + timezone.timedelta(seconds=2),
        )

        output = StringIO()
        call_command(
            'hide_duplicate_facebook_outbound_messages',
            session_id=session_id,
            stdout=output,
        )

        bot_message.refresh_from_db()
        graph_message.refresh_from_db()
        echo_message.refresh_from_db()

        self.assertFalse(bot_message.raw.get('hidden_duplicate'))
        self.assertTrue(graph_message.raw.get('hidden_duplicate'))
        self.assertTrue(echo_message.raw.get('hidden_duplicate'))
        self.assertIn('hidden_duplicates=2', output.getvalue())

    def test_hide_duplicate_facebook_outbound_messages_dry_run_does_not_write(self):
        session_id = 'facebook:cleanup-dry-run'
        Conversation.objects.create(
            session_id=session_id,
            channel='facebook',
            user_id='cleanup-dry-run',
        )

        sent_at = timezone.now()
        Message.objects.create(
            session_id=session_id,
            direction='out',
            type='text',
            text='Visible reply',
            raw={'source': 'flowise-bot'},
            ts=sent_at,
        )
        graph_message = Message.objects.create(
            session_id=session_id,
            direction='out',
            type='text',
            text='Visible reply',
            raw={'source': 'facebook-graph', 'id': 'graph-dry-run-1'},
            ts=sent_at + timezone.timedelta(seconds=1),
        )

        call_command(
            'hide_duplicate_facebook_outbound_messages',
            session_id=session_id,
            dry_run=True,
        )

        graph_message.refresh_from_db()
        self.assertFalse(graph_message.raw.get('hidden_duplicate'))


class IntegrationTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username='page-owner', password='secret')
        self.agent = User.objects.create_user(username='company-agent', password='secret')
        self.outsider = User.objects.create_user(username='outsider', password='secret')
        self.company = Company.objects.create(
            name='MobileCity Integration',
            code='MCI-TEST',
            slug='mobilecity-integration',
            created_by=self.owner,
        )
        UserRole.objects.create(
            user=self.agent,
            company=self.company,
            role='agent',
            is_active=True,
            created_by=self.owner,
        )
        self.page = FacebookPage.objects.create(
            page_id='627837993971505',
            page_name='MobileCity',
            app_id='app-123',
            app_secret='secret-123',
            page_access_token='page-token',
            user_access_token='user-token',
            token_expires_at=timezone.now() + timezone.timedelta(days=30),
            status='active',
            is_active=True,
            user=self.owner,
            company=self.company,
        )

    @patch.object(FacebookPage, 'send_text_message', return_value={'success': True, 'message_id': 'mid-123'})
    def test_send_facebook_message_uses_company_page_for_company_user(self, mock_send):
        success, response_data = send_facebook_message(
            psid='27143600328574957',
            text='Xin chào',
            page_id=self.page.page_id,
            user=self.agent,
        )

        self.assertTrue(success)
        self.assertEqual(response_data['message_id'], 'mid-123')
        mock_send.assert_called_once_with('27143600328574957', 'Xin chào')

    def test_send_facebook_message_returns_access_error_for_unrelated_user(self):
        success, response_data = send_facebook_message(
            psid='27143600328574957',
            text='Xin chào',
            page_id=self.page.page_id,
            user=self.outsider,
        )

        self.assertFalse(success)
        self.assertIn('not accessible', response_data['error'])

    @override_settings(ALLOWED_HOSTS=['testserver', '127.0.0.1', 'localhost'])
    @patch('core.facebook_views._sync_facebook_incoming_to_agent', return_value=True)
    @patch('core.facebook_views.sync_broadcast_new_conversation_to_dashboard')
    @patch('core.facebook_views.sync_broadcast_message_to_websocket')
    @patch('core.facebook_views.get_facebook_user_profile', return_value={'name': 'Image Sender'})
    def test_facebook_webhook_saves_image_only_message(
        self,
        mock_profile,
        mock_message_broadcast,
        mock_conversation_broadcast,
        mock_irc_sync,
    ):
        psid = 'image-only-user'
        image_url = 'https://example.com/customer-photo.jpg'
        payload = {
            'object': 'page',
            'entry': [
                {
                    'id': self.page.page_id,
                    'time': 1731234567000,
                    'messaging': [
                        {
                            'sender': {'id': psid},
                            'recipient': {'id': self.page.page_id},
                            'timestamp': 1731234567000,
                            'message': {
                                'mid': 'mid-image-only-1',
                                'attachments': [
                                    {
                                        'type': 'image',
                                        'payload': {'url': image_url},
                                    }
                                ],
                            },
                        }
                    ],
                }
            ],
        }

        response = self.client.post(
            '/facebook/webhook/',
            data=json.dumps(payload),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'status': 'ok'})

        session_id = f'facebook:{psid}'
        message = Message.objects.get(session_id=session_id)
        self.assertEqual(message.direction, 'in')
        self.assertEqual(message.type, 'image')
        self.assertEqual(message.text, '[Image]')
        self.assertEqual(message.attachments[0]['type'], 'image')
        self.assertEqual(message.attachments[0]['url'], image_url)
        self.assertEqual(message.raw['message']['mid'], 'mid-image-only-1')

        conversation = Conversation.objects.get(session_id=session_id)
        self.assertEqual(conversation.channel, 'facebook')
        self.assertEqual(conversation.user_id, psid)
        mock_profile.assert_called_once()
        mock_conversation_broadcast.assert_called_once()
        mock_message_broadcast.assert_called_once()
        mock_irc_sync.assert_called_once()

    @override_settings(
        ALLOWED_HOSTS=['testserver', '127.0.0.1', 'localhost'],
        FACEBOOK_REQUIRE_SIGNATURE=True,
        FACEBOOK_APP_SECRET='',
    )
    @patch('core.facebook_views.sync_broadcast_new_conversation_to_dashboard')
    @patch('core.facebook_views.sync_broadcast_message_to_websocket')
    @patch('core.facebook_views.get_facebook_user_profile', return_value={'name': 'Signed Sender'})
    def test_facebook_webhook_requires_valid_signature(
        self,
        mock_profile,
        mock_message_broadcast,
        mock_conversation_broadcast,
    ):
        payload = {
            'object': 'page',
            'entry': [
                {
                    'id': self.page.page_id,
                    'messaging': [
                        {
                            'sender': {'id': 'signed-user'},
                            'recipient': {'id': self.page.page_id},
                            'timestamp': 1731234567000,
                            'message': {'mid': 'mid-signed-1', 'text': 'hello'},
                        }
                    ],
                }
            ],
        }
        raw_body = json.dumps(payload).encode('utf-8')

        rejected = self.client.post(
            '/facebook/webhook/',
            data=raw_body,
            content_type='application/json',
            HTTP_X_HUB_SIGNATURE_256='sha256=invalid',
        )
        self.assertEqual(rejected.status_code, 403)
        self.assertFalse(Message.objects.filter(session_id='facebook:signed-user').exists())

        signature = 'sha256=' + hmac.new(
            self.page.app_secret.encode('utf-8'),
            raw_body,
            hashlib.sha256,
        ).hexdigest()
        accepted = self.client.post(
            '/facebook/webhook/',
            data=raw_body,
            content_type='application/json',
            HTTP_X_HUB_SIGNATURE_256=signature,
        )

        self.assertEqual(accepted.status_code, 200)
        self.assertTrue(Message.objects.filter(session_id='facebook:signed-user').exists())
        mock_profile.assert_called_once()
        mock_conversation_broadcast.assert_called_once()
        mock_message_broadcast.assert_called_once()


class FacebookOAuthClientTests(SimpleTestCase):
    @override_settings(FACEBOOK_GRAPH_API_VERSION='v25.0')
    def test_authorization_url_requests_minimal_page_messaging_scopes(self):
        client = FacebookOAuthClient(
            app_id='app-123',
            app_secret='secret-123',
            redirect_uri='https://example.com/facebook/oauth/callback/',
        )

        auth_url, _ = client.get_authorization_url(state='state-123')
        parsed = urlparse(auth_url)
        params = parse_qs(parsed.query)
        scopes = set(params['scope'][0].split(','))

        self.assertEqual(parsed.path, '/v25.0/dialog/oauth')
        self.assertTrue({
            'public_profile',
            'pages_show_list',
            'pages_manage_metadata',
            'pages_messaging',
        }.issubset(scopes))
        self.assertNotIn('pages_utility_messaging', scopes)
        self.assertNotIn('business_management', scopes)

    @override_settings(
        FACEBOOK_GRAPH_API_VERSION='v25.0',
        FACEBOOK_OAUTH_SCOPES=(
            'public_profile',
            'pages_show_list',
            'pages_manage_metadata',
            'pages_messaging',
            'pages_utility_messaging',
        ),
    )
    def test_authorization_url_allows_configured_review_scopes(self):
        client = FacebookOAuthClient(
            app_id='app-123',
            app_secret='secret-123',
            redirect_uri='https://example.com/facebook/oauth/callback/',
        )

        auth_url, _ = client.get_authorization_url(state='state-123')
        params = parse_qs(urlparse(auth_url).query)
        scopes = set(params['scope'][0].split(','))

        self.assertIn('pages_utility_messaging', scopes)

    @override_settings(FACEBOOK_GRAPH_API_VERSION='25.0')
    def test_facebook_graph_url_normalizes_version_prefix(self):
        self.assertEqual(
            facebook_graph_url('/me/conversations'),
            'https://graph.facebook.com/v25.0/me/conversations',
        )

    @override_settings(FACEBOOK_GRAPH_API_VERSION='v25.0')
    @patch('core.facebook_oauth.requests.get')
    def test_granular_scope_pages_fetches_target_pages(self, mock_get):
        debug_response = Mock()
        debug_response.status_code = 200
        debug_response.text = ''
        debug_response.json.return_value = {
            'data': {
                'granular_scopes': [
                    {'scope': 'pages_messaging', 'target_ids': ['page-1', 'page-2']},
                    {'scope': 'pages_show_list', 'target_ids': ['page-2']},
                    {'scope': 'email', 'target_ids': ['not-a-page']},
                ]
            }
        }
        page_1_response = Mock()
        page_1_response.status_code = 200
        page_1_response.text = ''
        page_1_response.json.return_value = {
            'id': 'page-1',
            'name': 'ARAR',
            'access_token': 'page-token-1',
        }
        page_2_response = Mock()
        page_2_response.status_code = 200
        page_2_response.text = ''
        page_2_response.json.return_value = {
            'id': 'page-2',
            'name': 'MobileCity',
            'access_token': 'page-token-2',
        }
        mock_get.side_effect = [debug_response, page_1_response, page_2_response]

        client = FacebookOAuthClient(
            app_id='app-123',
            app_secret='secret-123',
            redirect_uri='https://example.com/facebook/oauth/callback/',
        )

        result = client.get_pages_from_granular_scopes('user-token')

        self.assertTrue(result['success'])
        self.assertEqual(result['target_ids'], ['page-1', 'page-2'])
        self.assertEqual([page['id'] for page in result['pages']], ['page-1', 'page-2'])
        self.assertEqual(mock_get.call_count, 3)


class SecurityAndScaleTests(TestCase):
    def test_validate_outbound_url_blocks_localhost(self):
        ok, reason = validate_outbound_url(
            "http://127.0.0.1:8000/api",
            allowed_schemes=("https", "http"),
            allowed_hosts=[],
            allow_private_hosts=False,
        )
        self.assertFalse(ok)
        self.assertIn("Private/local", reason)

    def test_validate_outbound_url_allows_explicit_whitelist(self):
        ok, reason = validate_outbound_url(
            "https://10.10.10.10/api/v1/prediction/x",
            allowed_schemes=("https",),
            allowed_hosts=["10.10.10.10"],
            allow_private_hosts=False,
        )
        self.assertTrue(ok, reason)

    def test_validate_outbound_url_blocks_hostname_resolving_to_private_ip(self):
        with patch(
            'core.network_security.socket.getaddrinfo',
            return_value=[(None, None, None, None, ('10.0.0.5', 443))],
        ):
            ok, reason = validate_outbound_url(
                "https://cdn.example.com/image.jpg",
                allowed_schemes=("https",),
                allowed_hosts=[],
                allow_private_hosts=False,
            )

        self.assertFalse(ok)
        self.assertIn("resolves to private/local", reason)

    def test_build_flowise_prediction_url(self):
        url = build_flowise_prediction_url("https://flowise.example.com/api/v1", "abc-123")
        self.assertEqual(url, "https://flowise.example.com/api/v1/prediction/abc-123")

    def test_api_token_mark_used_throttled(self):
        token = ApiToken.objects.create(name="throttle", token="throttle-token", is_active=True)
        token.mark_used()
        first_used = token.last_used_at
        token.mark_used()
        token.refresh_from_db()
        self.assertEqual(token.last_used_at, first_used)

    @override_settings(API_TOKEN_LAST_USED_UPDATE_INTERVAL=0)
    def test_api_token_mark_used_unthrottled_when_interval_zero(self):
        old_used = timezone.now() - timezone.timedelta(days=1)
        token = ApiToken.objects.create(
            name="unthrottled",
            token="unthrottled-token",
            is_active=True,
            last_used_at=old_used,
        )

        self.assertTrue(token.mark_used())
        token.refresh_from_db()
        self.assertGreater(token.last_used_at, old_used)

    @override_settings(READINESS_CHECK_CACHE=False, READINESS_CHECK_REDIS=False, READINESS_CHECK_CELERY=False)
    def test_readyz_minimal(self):
        response = self.client.get("/readyz/")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["checks"]["database"])

    @override_settings(FLOWISE_WEBHOOK_SECRET='flowise-secret', FLOWISE_WEBHOOK_REQUIRE_SECRET=True)
    def test_flowise_webhook_rejects_missing_secret(self):
        response = self.client.post(
            "/flowise/webhook/",
            data=json.dumps({"chat_id": "web:secret-test"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 403)


class FacebookFlowiseConfigTests(TestCase):
    def test_facebook_page_flowise_config_parsing(self):
        page = FacebookPage(
            page_id='page-1',
            app_id='app-1',
            app_secret='secret-1',
            metadata={
                'flowise': {
                    'api_base': 'https://flowise-page.example.com/api/v1/prediction/',
                    'flow_id': 'flow-page',
                    'api_token': 'token-page',
                    'request_timeout': '45',
                    'allowed_hosts': 'flowise-page.example.com,flowise-backup.example.com',
                    'allow_private_hosts': 'false',
                }
            }
        )

        cfg = page.get_flowise_config()
        self.assertTrue(cfg['has_overrides'])
        self.assertEqual(cfg['api_base'], 'https://flowise-page.example.com/api/v1/prediction/')
        self.assertEqual(cfg['flow_id'], 'flow-page')
        self.assertEqual(cfg['api_token'], 'token-page')
        self.assertEqual(cfg['request_timeout'], 45)
        self.assertEqual(
            cfg['allowed_hosts'],
            ['flowise-page.example.com', 'flowise-backup.example.com']
        )
        self.assertFalse(cfg['allow_private_hosts'])

    @override_settings(
        FLOWISE_API_BASE='https://flowise-global.example.com/api/v1/prediction/',
        FLOWISE_FLOW_ID='global-flow',
        FLOWISE_API_TOKEN='global-token',
        FLOWISE_REQUEST_TIMEOUT=30,
        FLOWISE_ALLOWED_HOSTS=['flowise-global.example.com'],
        FLOWISE_ALLOW_PRIVATE_HOSTS=False,
        DEBUG=False,
    )
    def test_get_flowise_response_prefers_page_flowise_config(self):
        page = FacebookPage(
            page_id='page-override',
            app_id='app-2',
            app_secret='secret-2',
            metadata={
                'flowise': {
                    'api_base': 'https://flowise-page.example.com/api/v1/prediction/',
                    'flow_id': 'page-flow',
                    'api_token': 'page-token',
                    'request_timeout': 42,
                    'allowed_hosts': ['flowise-page.example.com'],
                    'allow_private_hosts': True,
                }
            }
        )

        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {'text': '**Xin chào**'}

        with patch('core.facebook_views.validate_outbound_url', return_value=(True, '')) as mock_validate:
            with patch('core.facebook_views.requests.post', return_value=mock_response) as mock_post:
                reply = facebook_views.get_flowise_response(
                    question='hello',
                    session_id='facebook:123',
                    customer_context={'customer_exists': False},
                    page=page,
                    facebook_message_id='mid-flowise-page-1',
                )

        self.assertEqual(reply, 'Xin chào')
        self.assertEqual(
            mock_post.call_args.kwargs['url'],
            'https://flowise-page.example.com/api/v1/prediction/page-flow'
        )
        self.assertEqual(
            mock_post.call_args.kwargs['headers']['Authorization'],
            'Bearer page-token'
        )
        self.assertEqual(mock_post.call_args.kwargs['timeout'], 42)
        self.assertEqual(
            mock_validate.call_args.kwargs['allowed_hosts'],
            ['flowise-page.example.com']
        )
        self.assertTrue(mock_validate.call_args.kwargs['allow_private_hosts'])
        self.assertEqual(
            mock_post.call_args.kwargs['json']['overrideConfig']['facebookMessageId'],
            'mid-flowise-page-1',
        )

    @override_settings(
        FLOWISE_API_BASE='https://flowise-global.example.com/api/v1/prediction/',
        FLOWISE_FLOW_ID='global-flow',
        FLOWISE_API_TOKEN='global-token',
        FLOWISE_REQUEST_TIMEOUT=30,
        FLOWISE_ALLOWED_HOSTS=['flowise-global.example.com'],
        FLOWISE_ALLOW_PRIVATE_HOSTS=False,
        DEBUG=False,
    )
    def test_get_flowise_response_uses_company_flowise_integration(self):
        owner = User.objects.create_user(username='company-flowise-owner', password='secret')
        company = Company.objects.create(
            name='Company Flowise',
            code='company-flowise',
            slug='company-flowise',
            created_by=owner,
        )
        ExternalIntegration.objects.create(
            company=company,
            name='Company Flowise API',
            provider='flowise',
            purpose='chatbot',
            base_url='https://flowise-company.example.com/api/v1/prediction/',
            auth_type='bearer',
            auth_secret='company-token',
            config={
                'flow_id': 'company-flow',
                'request_timeout': 17,
                'allowed_hosts': ['flowise-company.example.com'],
                'allow_private_hosts': True,
            },
        )
        page = FacebookPage(
            page_id='page-company-flowise',
            app_id='app-company',
            app_secret='secret-company',
            company=company,
        )

        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {'text': 'Company reply'}

        with patch('core.facebook_views.validate_outbound_url', return_value=(True, '')) as mock_validate:
            with patch('core.facebook_views.requests.post', return_value=mock_response) as mock_post:
                reply = facebook_views.get_flowise_response(
                    question='hello',
                    session_id='facebook:company',
                    customer_context={'customer_exists': False},
                    page=page,
                )

        self.assertEqual(reply, 'Company reply')
        self.assertEqual(
            mock_post.call_args.kwargs['url'],
            'https://flowise-company.example.com/api/v1/prediction/company-flow'
        )
        self.assertEqual(
            mock_post.call_args.kwargs['headers']['Authorization'],
            'Bearer company-token'
        )
        self.assertEqual(mock_post.call_args.kwargs['timeout'], 17)
        self.assertEqual(
            mock_validate.call_args.kwargs['allowed_hosts'],
            ['flowise-company.example.com']
        )
        self.assertTrue(mock_validate.call_args.kwargs['allow_private_hosts'])

    @override_settings(
        FLOWISE_API_BASE='https://flowise-global.example.com/api/v1/prediction/',
        FLOWISE_FLOW_ID='global-flow',
        FLOWISE_API_TOKEN='global-token',
        FLOWISE_REQUEST_TIMEOUT=30,
        FLOWISE_ALLOWED_HOSTS=['flowise-global.example.com'],
        FLOWISE_ALLOW_PRIVATE_HOSTS=False,
        FACEBOOK_FLOWISE_EMPTY_REPLY='Fallback test message',
        DEBUG=False,
    )
    def test_get_flowise_response_uses_fallback_when_text_empty(self):
        page = FacebookPage(
            page_id='page-empty',
            app_id='app-3',
            app_secret='secret-3',
        )

        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {'text': '', 'chatId': 'facebook:test'}

        with patch('core.facebook_views.validate_outbound_url', return_value=(True, '')):
            with patch('core.facebook_views.requests.post', return_value=mock_response):
                reply = facebook_views.get_flowise_response(
                    question='hello',
                    session_id='facebook:123',
                    customer_context={'customer_exists': False},
                    page=page,
                )

        self.assertEqual(reply, 'Fallback test message')


class ZaloFlowiseConfigTests(TestCase):
    def test_zalo_oa_flowise_config_parsing(self):
        oa = ZaloOfficialAccount(
            oa_id='oa-1',
            app_id='app-1',
            app_secret='secret-1',
            metadata={
                'flowise': {
                    'api_base': 'https://flowise-oa.example.com/api/v1/prediction/',
                    'flow_id': 'flow-oa',
                    'api_token': 'token-oa',
                    'request_timeout': '45',
                    'allowed_hosts': 'flowise-oa.example.com,flowise-backup.example.com',
                    'allow_private_hosts': 'false',
                }
            }
        )

        cfg = oa.get_flowise_config()
        self.assertTrue(cfg['has_overrides'])
        self.assertEqual(cfg['api_base'], 'https://flowise-oa.example.com/api/v1/prediction/')
        self.assertEqual(cfg['flow_id'], 'flow-oa')
        self.assertEqual(cfg['api_token'], 'token-oa')
        self.assertEqual(cfg['request_timeout'], 45)
        self.assertEqual(
            cfg['allowed_hosts'],
            ['flowise-oa.example.com', 'flowise-backup.example.com']
        )
        self.assertFalse(cfg['allow_private_hosts'])

    @override_settings(
        FLOWISE_API_BASE='https://flowise-global.example.com/api/v1/prediction/',
        FLOWISE_FLOW_ID='global-flow',
        FLOWISE_API_TOKEN='global-token',
        FLOWISE_REQUEST_TIMEOUT=30,
        FLOWISE_ALLOWED_HOSTS=['flowise-global.example.com'],
        FLOWISE_ALLOW_PRIVATE_HOSTS=False,
        DEBUG=False,
    )
    def test_get_flowise_response_prefers_oa_flowise_config(self):
        oa = ZaloOfficialAccount(
            oa_id='oa-override',
            app_id='app-2',
            app_secret='secret-2',
            metadata={
                'flowise': {
                    'api_base': 'https://flowise-oa.example.com/api/v1/prediction/',
                    'flow_id': 'oa-flow',
                    'api_token': 'oa-token',
                    'request_timeout': 42,
                    'allowed_hosts': ['flowise-oa.example.com'],
                    'allow_private_hosts': True,
                }
            }
        )

        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {'text': '**Xin chào**'}

        with patch('core.zalo_views.validate_outbound_url', return_value=(True, '')) as mock_validate:
            with patch('core.zalo_views.save_flowise_log'):
                with patch('core.zalo_views.requests.post', return_value=mock_response) as mock_post:
                    reply = zalo_views.get_flowise_response(
                        question='hello',
                        session_id='zalo:123',
                        customer_context={'customer_exists': False},
                        oa=oa,
                    )

        self.assertEqual(reply, 'Xin chào')
        self.assertEqual(
            mock_post.call_args.kwargs['url'],
            'https://flowise-oa.example.com/api/v1/prediction/oa-flow'
        )
        self.assertEqual(
            mock_post.call_args.kwargs['headers']['Authorization'],
            'Bearer oa-token'
        )
        self.assertEqual(mock_post.call_args.kwargs['timeout'], 42)
        self.assertEqual(
            mock_validate.call_args.kwargs['allowed_hosts'],
            ['flowise-oa.example.com']
        )
        self.assertTrue(mock_validate.call_args.kwargs['allow_private_hosts'])


    @override_settings(
        FLOWISE_API_BASE='https://flowise-global.example.com/api/v1/prediction/',
        FLOWISE_FLOW_ID='global-flow',
        FLOWISE_API_TOKEN='global-token',
        FLOWISE_REQUEST_TIMEOUT=30,
        FLOWISE_ALLOWED_HOSTS=['flowise-global.example.com'],
        FLOWISE_ALLOW_PRIVATE_HOSTS=False,
        DEBUG=False,
    )
    def test_get_flowise_response_uses_company_flowise_integration(self):
        owner = User.objects.create_user(username='zalo-company-flowise-owner', password='secret')
        company = Company.objects.create(
            name='Zalo Company Flowise',
            code='zalo-company-flowise',
            slug='zalo-company-flowise',
            created_by=owner,
        )
        ExternalIntegration.objects.create(
            company=company,
            name='Zalo Company Flowise API',
            provider='flowise',
            purpose='chatbot',
            base_url='https://flowise-zalo-company.example.com/api/v1/prediction/',
            auth_type='bearer',
            auth_secret='zalo-company-token',
            config={
                'flow_id': 'zalo-company-flow',
                'request_timeout': 19,
                'allowed_hosts': ['flowise-zalo-company.example.com'],
                'allow_private_hosts': True,
            },
        )
        oa = ZaloOfficialAccount(
            oa_id='oa-company-flowise',
            app_id='app-company',
            app_secret='secret-company',
            company=company,
        )

        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {'text': 'Company Zalo reply'}

        with patch('core.zalo_views.validate_outbound_url', return_value=(True, '')) as mock_validate:
            with patch('core.zalo_views.save_flowise_log'):
                with patch('core.zalo_views.requests.post', return_value=mock_response) as mock_post:
                    reply = zalo_views.get_flowise_response(
                        question='hello',
                        session_id='zalo:company',
                        customer_context={'customer_exists': False},
                        oa=oa,
                    )

        self.assertEqual(reply, 'Company Zalo reply')
        self.assertEqual(
            mock_post.call_args.kwargs['url'],
            'https://flowise-zalo-company.example.com/api/v1/prediction/zalo-company-flow'
        )
        self.assertEqual(
            mock_post.call_args.kwargs['headers']['Authorization'],
            'Bearer zalo-company-token'
        )
        self.assertEqual(mock_post.call_args.kwargs['timeout'], 19)
        self.assertEqual(
            mock_validate.call_args.kwargs['allowed_hosts'],
            ['flowise-zalo-company.example.com']
        )
        self.assertTrue(mock_validate.call_args.kwargs['allow_private_hosts'])


class ZaloOAuthTargetRoutingTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_superuser(
            username='zalo-oauth-user',
            email='zalo-oauth@example.com',
            password='StrongAdminPass123!',
        )
        self.company = Company.objects.create(
            name='IRC Zalo Test',
            code='IRC-ZALO-TEST',
            slug='irc-zalo-test',
            created_by=self.user,
        )
        self.oa = ZaloOfficialAccount.objects.create(
            oa_id='oa-123',
            oa_name='IRC Zalo OA',
            app_id='zalo-app-123',
            app_secret='zalo-secret-123',
            access_token='zalo-access-token',
            refresh_token='zalo-refresh-token',
            token_expires_at=timezone.now() + timezone.timedelta(days=7),
            status='active',
            is_active=True,
            user=self.user,
            company=self.company,
        )

    def test_zalo_oauth_connect_preserves_company_id(self):
        self.client.force_login(self.user)

        response = self.client.get(f'/zalo/oauth/connect/?company_id={self.company.id}', secure=True)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], f'/zalo/oauth/start/?company_id={self.company.id}')

    @patch('core.zalo_views.ZaloOAuthClient.get_authorization_url')
    def test_zalo_oauth_start_persists_target_company_context(self, mock_get_authorization_url):
        self.client.force_login(self.user)
        mock_get_authorization_url.return_value = ('https://zalo.example/oauth', 'state-123', 'verifier-123')

        response = self.client.get(f'/zalo/oauth/start/?company_id={self.company.id}', secure=True)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], 'https://zalo.example/oauth')

        session = self.client.session
        self.assertEqual(session['zalo_app_id'], self.oa.app_id)
        self.assertEqual(session['zalo_app_secret'], self.oa.app_secret)
        self.assertEqual(session['zalo_target_company_id'], str(self.company.id))


@override_settings(ALLOWED_HOSTS=['testserver', 'chat.mobilecity.vn', 'localhost', '127.0.0.1'])
class FacebookOAuthTargetRoutingTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(username='oauth-user', password='secret')
        self.company = Company.objects.create(
            name='MobileCity Test',
            code='MC-TEST',
            slug='mobilecity-test',
            created_by=self.user,
        )
        self.page = FacebookPage.objects.create(
            page_id='627837993971505',
            page_name='MobileCity',
            app_id='app-123',
            app_secret='secret-123',
            page_access_token='page-token',
            user_access_token='user-token',
            token_expires_at=timezone.now() + timezone.timedelta(days=30),
            status='active',
            is_active=True,
            user=self.user,
            company=self.company,
        )

    def test_admin_oauth_button_includes_target_context(self):
        admin_view = FacebookPageAdmin(FacebookPage, AdminSite())
        html = str(admin_view.oauth_connect_button(self.page))

        self.assertIn('app_id=app-123', html)
        self.assertIn(f'page_id={self.page.page_id}', html)
        self.assertIn(f'target_id={self.page.id}', html)

    @patch('core.facebook_views.FacebookOAuthClient.get_authorization_url')
    def test_oauth_start_persists_target_context(self, mock_get_authorization_url):
        self.client.force_login(self.user)
        mock_get_authorization_url.return_value = ('https://facebook.example/oauth', 'state-123')

        response = self.client.get(
            f'/facebook/oauth/start/?app_id={self.page.app_id}'
            f'&page_id={self.page.page_id}&target_id={self.page.id}',
            secure=True,
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], 'https://facebook.example/oauth')

        session = self.client.session
        self.assertEqual(session['facebook_app_id'], self.page.app_id)
        self.assertEqual(session['facebook_app_secret'], self.page.app_secret)
        self.assertEqual(session['facebook_target_page_id'], self.page.page_id)
        self.assertEqual(session['facebook_target_record_id'], str(self.page.id))

    def test_oauth_start_requires_login(self):
        response = self.client.get(
            f'/facebook/oauth/start/?app_id={self.page.app_id}'
            f'&page_id={self.page.page_id}&target_id={self.page.id}',
            secure=True,
        )

        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response['Location'])

    def test_oauth_apps_does_not_return_app_secret(self):
        self.client.force_login(self.user)

        response = self.client.get('/facebook/oauth/apps/', secure=True)

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload['apps'])
        self.assertEqual(payload['apps'][0]['app_id'], self.page.app_id)
        self.assertNotIn('app_secret', payload['apps'][0])
        self.assertTrue(payload['apps'][0]['has_app_secret'])

    @patch('core.facebook_views.FacebookOAuthClient.get_authorization_url')
    def test_oauth_start_uses_seed_credentials_for_target_company(self, mock_get_authorization_url):
        other_user = User.objects.create_user(username='target-company-user', password='secret')
        target_company = Company.objects.create(
            name='Target Company',
            code='TARGET-COMPANY',
            slug='target-company',
            created_by=self.user,
        )
        UserRole.objects.create(
            user=other_user,
            company=target_company,
            role='admin',
            is_active=True,
            created_by=self.user,
        )
        seed_owner = User.objects.create_user(username='seed-owner', password='secret')
        seed_company = Company.objects.create(
            name='Seed Company',
            code='SEED-COMPANY',
            slug='seed-company',
            created_by=self.user,
        )
        FacebookPage.objects.create(
            page_id='seed-page-id',
            page_name='Seed Page',
            app_id='seed-app-id',
            app_secret='seed-app-secret',
            page_access_token='seed-page-token',
            user_access_token='seed-user-token',
            token_expires_at=timezone.now() + timezone.timedelta(days=30),
            status='active',
            is_active=True,
            user=seed_owner,
            company=seed_company,
        )
        self.client.force_login(other_user)
        mock_get_authorization_url.return_value = ('https://facebook.example/oauth', 'state-456')

        response = self.client.get(
            f'/facebook/oauth/start/?company_id={target_company.id}',
            secure=True,
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], 'https://facebook.example/oauth')
        session = self.client.session
        self.assertEqual(session['facebook_app_id'], 'seed-app-id')
        self.assertEqual(session['facebook_app_secret'], 'seed-app-secret')
        self.assertEqual(session['facebook_target_company_id'], str(target_company.id))

    @patch('core.facebook_views.create_or_update_page_from_oauth')
    def test_oauth_callback_uses_target_record_context(self, mock_create_or_update_page):
        self.client.force_login(self.user)
        session = self.client.session
        session['facebook_app_id'] = self.page.app_id
        session['facebook_app_secret'] = self.page.app_secret
        session['facebook_target_page_id'] = 'wrong-page-id'
        session['facebook_target_record_id'] = str(self.page.id)
        session['facebook_oauth_state'] = 'state-123'
        session.save()

        mock_create_or_update_page.return_value = (self.page, None)

        response = self.client.get('/facebook/oauth/callback/?code=test-code&state=state-123', secure=True)

        self.assertEqual(response.status_code, 200)
        mock_create_or_update_page.assert_called_once_with(
            self.page.app_id,
            self.page.app_secret,
            'test-code',
            page_id=self.page.page_id,
            user=self.user,
            company=self.company,
        )
        self.assertNotIn('facebook_target_page_id', self.client.session)
        self.assertNotIn('facebook_target_record_id', self.client.session)


class KPIHelperTests(SimpleTestCase):
    def _tool_payload(self, used_tools):
        return {
            'text': 'Dạ mẫu này đang có hàng ạ.',
            'agentFlowExecutedData': [
                {
                    'data': {
                        'output': {
                            'usedTools': used_tools,
                        }
                    }
                }
            ],
        }

    def test_tool_output_missing_ignores_early_empty_duplicate(self):
        from core.flowise_log_utils import analyze_flowise_log

        payload = self._tool_payload([
            {'tool': 'sql_sum', 'toolInput': {'input': 'iphone 15'}, 'toolOutput': None},
            {
                'tool': 'sql_sum',
                'toolInput': {'input': 'iphone 15'},
                'toolOutput': '{"meta":{"count":1,"intent":"ask_stock"},"phones":[{}]}',
            },
        ])

        flags, _summary = analyze_flowise_log('iphone 15 còn không', payload['text'], 200, False, '', payload)

        self.assertNotIn('tool_output_missing', flags)

    def test_tool_output_missing_flags_when_all_entries_are_empty(self):
        from core.flowise_log_utils import analyze_flowise_log

        payload = self._tool_payload([
            {'tool': 'sql_sum', 'toolInput': {'input': 'iphone 15'}, 'toolOutput': None},
            {'tool': 'sql_sum', 'toolInput': {'input': 'iphone 15'}, 'toolOutput': None},
        ])

        flags, _summary = analyze_flowise_log('iphone 15 còn không', payload['text'], 200, False, '', payload)

        self.assertIn('tool_output_missing', flags)

    def test_empty_used_tools_does_not_crash_or_flag_tool_output(self):
        from core.flowise_log_utils import analyze_flowise_log

        payload = self._tool_payload([])

        flags, _summary = analyze_flowise_log('xin chào', payload['text'], 200, False, '', payload)

        self.assertNotIn('tool_output_missing', flags)

    def test_request_only_tool_call_does_not_flag_tool_output_missing(self):
        from core.flowise_log_utils import analyze_flowise_log

        payload = {
            'text': 'Dạ em đang kiểm tra ạ.',
            'tool_calls': [{'name': 'sql_sum', 'args': {'input': 'iphone 15'}}],
        }

        flags, _summary = analyze_flowise_log('iphone 15 còn không', payload['text'], 200, False, '', payload)

        self.assertNotIn('tool_output_missing', flags)

    def test_extract_ai_usage_reads_nested_flowise_usage_metadata(self):
        from core.kpi import extract_ai_usage

        usage = extract_ai_usage({
            'agentFlowExecutedData': [
                {
                    'data': {
                        'output': {
                            'usageMetadata': {
                                'input_tokens': 2189,
                                'output_tokens': 398,
                                'total_tokens': 2587,
                            },
                            'responseMetadata': {
                                'usage': {
                                    'prompt_tokens': 2189,
                                    'completion_tokens': 398,
                                    'total_tokens': 2587,
                                }
                            },
                        }
                    }
                }
            ]
        })

        self.assertEqual(usage['input_tokens'], 2189)
        self.assertEqual(usage['output_tokens'], 398)
        self.assertEqual(usage['total_tokens'], 2587)

    def test_extract_ai_usage_reads_verified_flowise_shape_without_double_counting(self):
        from core.kpi import extract_ai_usage

        usage = extract_ai_usage({
            'agentFlowExecutedData': [
                {
                    'data': {
                        'output': {
                            'usageMetadata': {
                                'input_tokens': 12712,
                                'output_tokens': 305,
                                'total_tokens': 13017,
                            },
                            'responseMetadata': {
                                'usage': {
                                    'prompt_tokens': 12712,
                                    'completion_tokens': 305,
                                    'total_tokens': 13017,
                                },
                                'x_groq': {
                                    'usage': {
                                        'prompt_tokens': 12712,
                                        'completion_tokens': 305,
                                        'total_tokens': 13017,
                                    }
                                },
                            },
                        }
                    }
                }
            ]
        })

        self.assertEqual(usage['input_tokens'], 12712)
        self.assertEqual(usage['output_tokens'], 305)
        self.assertEqual(usage['total_tokens'], 13017)

    def test_phone_ask_detection_handles_vietnamese_abbreviation(self):
        from core.kpi import bot_reply_asks_for_phone

        self.assertTrue(bot_reply_asks_for_phone('Anh/chị cho em xin SĐT để bên em hỗ trợ ạ.'))

    def test_phone_ask_detection_handles_expected_variants(self):
        from core.kpi import bot_reply_asks_for_phone

        samples = [
            'Cho em xin SĐT của anh/chị ạ.',
            'Cho em xin sđt của anh/chị ạ.',
            'Anh/chị để lại số điện thoại giúp em.',
            'Please share your phone so shop can call back.',
            'anh gui sdt giup em nhe',
        ]

        for text in samples:
            with self.subTest(text=text):
                self.assertTrue(bot_reply_asks_for_phone(text))


class KPIRegressionTests(TestCase):
    def _conversation_with_messages(self, *, metadata=None, mode='bot', inbound_count=2, escalated=False):
        conversation = Conversation.objects.create(
            session_id=f'facebook:{uuid.uuid4()}',
            channel='facebook',
            user_id=str(uuid.uuid4()),
            mode=mode,
            metadata=metadata or {},
            first_escalated_to_human_at=timezone.now() if escalated else None,
        )
        for index in range(inbound_count):
            Message.objects.create(
                session_id=conversation.session_id,
                direction='in',
                type='text',
                text=f'khach hoi {index}',
            )
        return conversation

    @override_settings(KPI_PHONE_ASK_MIN_INBOUND_MESSAGES=2, KPI_PHONE_ASK_COOLDOWN_MINUTES=5)
    def test_phone_asked_metadata_prevents_duplicate_should_ask(self):
        from core.kpi import analyze_bot_collection_asks
        from core.utils import should_ask_for_phone

        conversation = self._conversation_with_messages()

        analyze_bot_collection_asks(
            session_id=conversation.session_id,
            response_text='Anh/chị cho em xin SĐT để bên em hỗ trợ nhanh hơn ạ.',
            source='test',
        )
        conversation.refresh_from_db()

        self.assertIn('phone_asked_at', conversation.metadata)
        self.assertFalse(should_ask_for_phone(conversation))

    @override_settings(KPI_NEED_ASK_MIN_INBOUND_MESSAGES=2, KPI_NEED_ASK_COOLDOWN_MINUTES=5)
    def test_need_should_ask_event_makes_kpi_12_denominator_non_zero(self):
        from core.kpi import analyze_bot_collection_asks
        from core.models import ConversationKPIEvent

        conversation = self._conversation_with_messages()

        analyze_bot_collection_asks(
            session_id=conversation.session_id,
            response_text='Dạ em đang kiểm tra thông tin cho anh/chị ạ.',
            source='test',
        )

        denominator = ConversationKPIEvent.objects.filter(
            conversation=conversation,
            event_type__in=['need_should_ask', 'need_ask_missed'],
        ).count()
        self.assertGreater(denominator, 0)
        self.assertTrue(
            ConversationKPIEvent.objects.filter(
                conversation=conversation,
                event_type='need_should_ask',
            ).exists()
        )

    @override_settings(KPI_PHONE_ASK_MIN_INBOUND_MESSAGES=2, KPI_PHONE_ASK_COOLDOWN_MINUTES=5)
    def test_phone_safety_net_skips_when_customer_record_has_phone(self):
        from core.facebook_views import _append_phone_request_if_needed

        conversation = self._conversation_with_messages()
        Customer.objects.create(conversation=conversation, phone='0901234567')

        text, appended = _append_phone_request_if_needed('Dạ em kiểm tra rồi ạ.', conversation.session_id)

        self.assertEqual(text, 'Dạ em kiểm tra rồi ạ.')
        self.assertFalse(appended)

    @override_settings(KPI_PHONE_ASK_MIN_INBOUND_MESSAGES=2, KPI_PHONE_ASK_COOLDOWN_MINUTES=5)
    def test_phone_safety_net_skips_during_cooldown_and_human_handoff(self):
        from core.facebook_views import _append_phone_request_if_needed

        cooldown_conversation = self._conversation_with_messages(
            metadata={'phone_asked_at': timezone.now().isoformat()}
        )
        _text, appended = _append_phone_request_if_needed('Dạ em kiểm tra rồi ạ.', cooldown_conversation.session_id)
        self.assertFalse(appended)

        human_conversation = self._conversation_with_messages(mode='human', escalated=True)
        _text, appended = _append_phone_request_if_needed('Dạ em kiểm tra rồi ạ.', human_conversation.session_id)
        self.assertFalse(appended)

    @override_settings(KPI_PHONE_ASK_MIN_INBOUND_MESSAGES=2, KPI_PHONE_ASK_COOLDOWN_MINUTES=5)
    def test_phone_safety_net_appends_when_phone_is_due(self):
        from core.facebook_views import _append_phone_request_if_needed

        conversation = self._conversation_with_messages()

        text, appended = _append_phone_request_if_needed('Dạ em kiểm tra rồi ạ.', conversation.session_id)

        self.assertTrue(appended)
        self.assertIn('SĐT', text)

    def test_sales_lead_created_signal_enqueues_once_after_commit(self):
        customer = SalesCustomer.objects.create(phone='0901234567')

        with patch('core.tasks.notify_sales_lead_created_task.delay') as mock_delay:
            with self.captureOnCommitCallbacks(execute=True):
                lead = SalesLead.objects.create(customer=customer, status='new')

            mock_delay.assert_called_once_with(str(lead.pk))

            lead.product_interest_text = 'iPhone 15'
            lead.save(update_fields=['product_interest_text'])

            mock_delay.assert_called_once_with(str(lead.pk))

    def test_sales_lead_created_notification_log_contains_handoff_fields(self):
        from core.tasks import notify_sales_lead_created_task

        conversation = self._conversation_with_messages(inbound_count=0)
        customer = SalesCustomer.objects.create(phone='0901234567')
        lead = SalesLead.objects.create(
            customer=customer,
            conversation=conversation,
            status='new',
            source_channel='facebook',
        )

        with patch('core.tasks.close_old_connections'), self.assertLogs('core.tasks', level='WARNING') as logs:
            result = notify_sales_lead_created_task.run(str(lead.pk))

        self.assertTrue(result)
        joined = '\n'.join(logs.output)
        self.assertIn(str(lead.pk), joined)
        self.assertIn(str(conversation.pk), joined)
        self.assertIn(customer.phone, joined)
        self.assertIn(lead.created_at.isoformat(), joined)

    def test_sales_lead_qualified_at_auto_set_for_proposal_and_not_overwritten(self):
        customer = SalesCustomer.objects.create(phone='0901234567')
        lead = SalesLead.objects.create(customer=customer, status='proposal')
        first_qualified_at = lead.qualified_at

        self.assertIsNotNone(first_qualified_at)

        lead.product_interest_text = 'iPhone 15'
        lead.save(update_fields=['product_interest_text'])
        lead.refresh_from_db()

        self.assertEqual(lead.qualified_at, first_qualified_at)

    def test_sales_lead_qualified_at_not_set_for_new_status(self):
        customer = SalesCustomer.objects.create(phone='0901234567')
        lead = SalesLead.objects.create(customer=customer, status='new')

        self.assertIsNone(lead.qualified_at)



GOOGLE_OAUTH_TEST_SETTINGS = {
    'GOOGLE_OAUTH_ENABLED': True,
    'GOOGLE_OAUTH_AUTO_PROVISION': False,
    'GOOGLE_OAUTH_CLIENT_ID': 'test-client-id.apps.googleusercontent.com',
    'GOOGLE_OAUTH_CLIENT_SECRET': 'test-client-secret',
    'GOOGLE_OAUTH_REDIRECT_URI': 'http://testserver/auth/google/callback/',
    'GOOGLE_OAUTH_HOSTED_DOMAIN': '',
}


def build_fake_id_token(claims):
    """
    Tạo JWT giả cho test. Chữ ký không quan trọng vì verify_id_token chỉ kiểm
    tra claim (token thật luôn đến trực tiếp từ token endpoint qua TLS).
    """
    def encode_segment(payload):
        raw = json.dumps(payload).encode('utf-8')
        return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')

    header = encode_segment({'alg': 'RS256', 'typ': 'JWT'})
    return f"{header}.{encode_segment(claims)}.fake-signature"


@override_settings(**GOOGLE_OAUTH_TEST_SETTINGS)
class GoogleOAuthLoginTests(TestCase):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.client = Client()
        self.company = Company.objects.create(name='Mobile City', code='MC-TEST', slug='mc-test')
        self.user = User.objects.create_user(
            username='nhanvien',
            email='Nhanvien@Arar.vn',
            password='irrelevant-for-oauth',
        )
        UserRole.objects.create(user=self.user, company=self.company, role='agent')

    # ----- helpers -----

    def start_flow(self, next_url=None):
        data = {'next': next_url} if next_url else {}
        response = self.client.post('/auth/google/start/', data)
        self.assertEqual(response.status_code, 302)
        query = parse_qs(urlparse(response['Location']).query)
        return response, query

    def default_claims(self, **overrides):
        now = int(time.time())
        claims = {
            'iss': 'https://accounts.google.com',
            'aud': GOOGLE_OAUTH_TEST_SETTINGS['GOOGLE_OAUTH_CLIENT_ID'],
            'sub': '1234567890',
            'iat': now,
            'exp': now + 3600,
            'email': 'nhanvien@arar.vn',
            'email_verified': True,
            'given_name': 'Nhan',
            'family_name': 'Vien',
            'name': 'Nhan Vien',
        }
        claims.update(overrides)
        return claims

    def complete_callback(self, claims=None, state=None, next_url=None, code='auth-code'):
        _, query = self.start_flow(next_url=next_url)
        flow_state = query['state'][0]
        flow_nonce = query['nonce'][0]

        payload = claims if claims is not None else self.default_claims()
        payload.setdefault('nonce', flow_nonce)

        token_response = Mock(status_code=200)
        token_response.json.return_value = {'id_token': build_fake_id_token(payload)}

        with patch('core.google_oauth.requests.post', return_value=token_response) as mocked_post:
            response = self.client.get('/auth/google/callback/', {
                'code': code,
                'state': state if state is not None else flow_state,
            })
        return response, mocked_post

    def assertNotLoggedIn(self, response):
        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlparse(response['Location']).path, '/login/')
        self.assertNotIn('_auth_user_id', self.client.session)

    # ----- authorization request -----

    def test_start_flow_redirects_to_google_with_pkce_state_and_nonce(self):
        response, query = self.start_flow()

        location = response['Location']
        self.assertTrue(location.startswith('https://accounts.google.com/o/oauth2/v2/auth?'))
        self.assertEqual(query['client_id'][0], GOOGLE_OAUTH_TEST_SETTINGS['GOOGLE_OAUTH_CLIENT_ID'])
        self.assertEqual(query['response_type'][0], 'code')
        self.assertEqual(query['code_challenge_method'][0], 'S256')
        self.assertEqual(query['redirect_uri'][0], GOOGLE_OAUTH_TEST_SETTINGS['GOOGLE_OAUTH_REDIRECT_URI'])
        self.assertIn('openid', query['scope'][0].split(' '))

        flow = self.client.session['google_oauth_flow']
        self.assertEqual(flow['state'], query['state'][0])
        self.assertEqual(flow['nonce'], query['nonce'][0])

        from core.google_oauth import build_code_challenge

        self.assertEqual(build_code_challenge(flow['code_verifier']), query['code_challenge'][0])

    def test_start_flow_rejects_get(self):
        self.assertEqual(self.client.get('/auth/google/start/').status_code, 405)

    def test_start_flow_drops_unsafe_next(self):
        self.start_flow(next_url='https://evil.example.com/steal')
        self.assertEqual(self.client.session['google_oauth_flow']['next'], '')

    @override_settings(GOOGLE_OAUTH_ENABLED=False)
    def test_start_flow_disabled(self):
        response = self.client.post('/auth/google/start/')
        self.assertNotLoggedIn(response)
        self.assertNotIn('google_oauth_flow', self.client.session)

    @override_settings(GOOGLE_OAUTH_ENABLED=False)
    def test_login_page_hides_google_button_when_disabled(self):
        response = self.client.get('/login/')
        self.assertNotContains(response, 'Đăng nhập bằng Google')

    def test_login_page_shows_google_button_when_enabled(self):
        response = self.client.get('/login/')
        self.assertContains(response, 'Tiếp tục bằng Google')
        self.assertContains(response, '/auth/google/start/')

    # ----- callback: happy path -----

    def test_callback_logs_in_and_sends_unfinished_company_to_checklist(self):
        response, mocked_post = self.complete_callback()

        self.assertEqual(response.status_code, 302)
        # Công ty chưa thiết lập xong nên vào checklist thay vì dashboard rỗng.
        self.assertEqual(response['Location'], '/bat-dau/')
        self.assertEqual(int(self.client.session['_auth_user_id']), self.user.pk)

        # Code verifier phải được gửi kèm khi đổi code (PKCE).
        sent = mocked_post.call_args.kwargs['data']
        self.assertEqual(sent['grant_type'], 'authorization_code')
        self.assertEqual(sent['code'], 'auth-code')
        self.assertIn('code_verifier', sent)

        # Flow chỉ dùng một lần.
        self.assertNotIn('google_oauth_flow', self.client.session)

    def test_callback_redirects_to_company_when_onboarding_done(self):
        self.company.onboarding_completed_at = timezone.now()
        self.company.save(update_fields=['onboarding_completed_at'])

        response, _ = self.complete_callback()

        self.assertEqual(response['Location'], f'/{self.company.slug}/')

    def test_callback_matches_email_case_insensitively_and_fills_empty_names(self):
        self.complete_callback(claims=self.default_claims(email='NHANVIEN@arar.VN'))

        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, 'Nhan')
        self.assertEqual(self.user.last_name, 'Vien')

    def test_callback_does_not_overwrite_existing_names(self):
        self.user.first_name = 'Tên'
        self.user.last_name = 'Cũ'
        self.user.save(update_fields=['first_name', 'last_name'])

        self.complete_callback()

        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, 'Tên')
        self.assertEqual(self.user.last_name, 'Cũ')

    def test_callback_honours_safe_next(self):
        response, _ = self.complete_callback(next_url='/customers/')
        self.assertEqual(response['Location'], '/customers/')

    def test_callback_writes_audit_log(self):
        from core.admin_models import AuditLog

        self.complete_callback()

        entry = AuditLog.objects.filter(user=self.user, action='login').first()
        self.assertIsNotNone(entry)
        self.assertEqual(entry.company, self.company)
        self.assertEqual(entry.metadata.get('method'), 'Google')

    # ----- callback: rejections -----

    def test_callback_rejects_state_mismatch(self):
        response, mocked_post = self.complete_callback(state='forged-state')
        self.assertNotLoggedIn(response)
        mocked_post.assert_not_called()

    def test_callback_rejects_replayed_flow(self):
        _, query = self.start_flow()
        state = query['state'][0]
        claims = self.default_claims(nonce=query['nonce'][0])

        token_response = Mock(status_code=200)
        token_response.json.return_value = {'id_token': build_fake_id_token(claims)}

        with patch('core.google_oauth.requests.post', return_value=token_response):
            first = self.client.get('/auth/google/callback/', {'code': 'c1', 'state': state})
            self.assertEqual(int(self.client.session['_auth_user_id']), self.user.pk)

            second = self.client.get('/auth/google/callback/', {'code': 'c1', 'state': state})

        self.assertEqual(first.status_code, 302)
        self.assertEqual(urlparse(second['Location']).path, '/login/')

    def test_callback_rejects_missing_code(self):
        _, query = self.start_flow()
        response = self.client.get('/auth/google/callback/', {'state': query['state'][0]})
        self.assertNotLoggedIn(response)

    def test_callback_rejects_nonce_mismatch(self):
        response, _ = self.complete_callback(claims=self.default_claims(nonce='wrong-nonce'))
        self.assertNotLoggedIn(response)

    def test_callback_rejects_wrong_audience(self):
        response, _ = self.complete_callback(claims=self.default_claims(aud='other-client-id'))
        self.assertNotLoggedIn(response)

    def test_callback_rejects_wrong_issuer(self):
        response, _ = self.complete_callback(claims=self.default_claims(iss='https://evil.example.com'))
        self.assertNotLoggedIn(response)

    def test_callback_rejects_expired_id_token(self):
        now = int(time.time())
        response, _ = self.complete_callback(
            claims=self.default_claims(iat=now - 7200, exp=now - 3600)
        )
        self.assertNotLoggedIn(response)

    def test_callback_rejects_unverified_email(self):
        response, _ = self.complete_callback(claims=self.default_claims(email_verified=False))
        self.assertNotLoggedIn(response)

    def test_callback_rejects_unknown_email(self):
        response, _ = self.complete_callback(claims=self.default_claims(email='nguoila@gmail.com'))
        self.assertNotLoggedIn(response)

    @override_settings(GOOGLE_OAUTH_AUTO_PROVISION=True)
    def test_callback_auto_provisions_user_workspace_and_admin_role(self):
        from core.accounts import get_user_by_email

        response, _ = self.complete_callback(
            claims=self.default_claims(
                email='nguoi.moi@gmail.com',
                given_name='Người',
                family_name='Mới',
                name='Người Mới',
            )
        )

        user = get_user_by_email('nguoi.moi@gmail.com')
        role = UserRole.objects.select_related('company').get(user=user)

        self.assertEqual(response['Location'], '/bat-dau/')
        self.assertEqual(int(self.client.session['_auth_user_id']), user.pk)
        self.assertFalse(user.has_usable_password())
        self.assertEqual(role.role, 'admin')
        self.assertTrue(role.is_active)
        self.assertEqual(role.company.code, f'GOOGLE-{user.pk}')
        self.assertEqual(role.company.slug, f'workspace-{user.pk}')
        self.assertTrue(role.company.metadata['auto_provisioned'])

    @override_settings(GOOGLE_OAUTH_AUTO_PROVISION=True)
    def test_auto_provision_assigns_workspace_to_existing_user_without_company(self):
        orphan = User.objects.create_user(
            username='chua-co-cong-ty@gmail.com',
            email='chua-co-cong-ty@gmail.com',
            password='pw-existing-12345',
        )

        response, _ = self.complete_callback(
            claims=self.default_claims(email=orphan.email)
        )

        role = UserRole.objects.get(user=orphan)
        self.assertEqual(response['Location'], '/bat-dau/')
        self.assertEqual(role.role, 'admin')

    @override_settings(GOOGLE_OAUTH_AUTO_PROVISION=True)
    def test_auto_provision_is_idempotent(self):
        claims = self.default_claims(email='lap-lai@gmail.com')

        self.complete_callback(claims=claims)
        self.client.logout()
        self.complete_callback(claims=claims)

        user = User.objects.get(email='lap-lai@gmail.com')
        self.assertEqual(UserRole.objects.filter(user=user).count(), 1)
        self.assertEqual(Company.objects.filter(code=f'GOOGLE-{user.pk}').count(), 1)

    def test_callback_rejects_inactive_user(self):
        self.user.is_active = False
        self.user.save(update_fields=['is_active'])

        response, _ = self.complete_callback()
        self.assertNotLoggedIn(response)

    def test_duplicate_email_can_no_longer_exist(self):
        """
        Trước đây hai user cùng email khiến Google login không biết chọn ai.
        Nay unique index trên LOWER(email) chặn ngay từ tầng DB nên tình huống
        nhập nhằng không còn dựng lại được.
        """
        from django.db import IntegrityError, transaction

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                User.objects.create_user(username='trung-email', email='nhanvien@arar.vn')

    def test_callback_rejects_provider_error(self):
        self.start_flow()
        response = self.client.get('/auth/google/callback/', {'error': 'access_denied'})
        self.assertNotLoggedIn(response)
        self.assertNotIn('google_oauth_flow', self.client.session)

    def test_callback_handles_token_endpoint_failure(self):
        _, query = self.start_flow()
        failed = Mock(status_code=400, text='{"error":"invalid_grant"}')

        with patch('core.google_oauth.requests.post', return_value=failed):
            response = self.client.get('/auth/google/callback/', {
                'code': 'auth-code',
                'state': query['state'][0],
            })

        self.assertNotLoggedIn(response)

    @override_settings(GOOGLE_OAUTH_HOSTED_DOMAIN='arar.vn')
    def test_callback_enforces_hosted_domain(self):
        rejected, _ = self.complete_callback(claims=self.default_claims(hd='gmail.com'))
        self.assertNotLoggedIn(rejected)

        accepted, _ = self.complete_callback(claims=self.default_claims(hd='arar.vn'))
        self.assertEqual(int(self.client.session['_auth_user_id']), self.user.pk)

    # ----- password login vẫn phải hoạt động -----

    def test_password_login_still_works(self):
        response = self.client.post('/login/', {
            'username': 'nhanvien',
            'password': 'irrelevant-for-oauth',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(int(self.client.session['_auth_user_id']), self.user.pk)


class CompanyIsolationTests(TestCase):
    """
    Chứng minh dữ liệu của một công ty không lộ sang công ty khác.

    Mỗi test dựng hai công ty có dữ liệu riêng rồi kiểm tra user của công ty A
    không thấy được gì của công ty B.
    """

    def setUp(self):
        from django.core.cache import cache

        cache.clear()

        self.company_a = Company.objects.create(name='Công ty A', code='CTA', slug='cta')
        self.company_b = Company.objects.create(name='Công ty B', code='CTB', slug='ctb')

        self.user_a = User.objects.create_user(username='user-a', password='pw-a-12345')
        UserRole.objects.create(user=self.user_a, company=self.company_a, role='admin')

        self.orphan = User.objects.create_user(username='orphan', password='pw-o-12345')

        self.conv_a = self._make_conversation(self.company_a, 'web:aaa', 'Khách của A')
        self.conv_b = self._make_conversation(self.company_b, 'web:bbb', 'Khách của B')

        self.client = Client()

    def _make_conversation(self, company, session_id, customer_name):
        conversation = Conversation.objects.create(
            company=company,
            session_id=session_id,
            channel='web',
            user_id=session_id.split(':')[1],
            mode='human',
        )
        Message.objects.create(session_id=session_id, direction='in', text=f'tin nhắn {session_id}')
        Customer.objects.create(conversation=conversation, name=customer_name, phone='090000000')
        return conversation

    def login_as(self, user):
        self.client.force_login(user)

    # ----- lưới an toàn ở tầng model -----

    def test_message_inherits_company_from_conversation(self):
        message = Message.objects.get(session_id='web:aaa')
        self.assertEqual(message.company, self.company_a)

    def test_customer_inherits_company_from_conversation(self):
        customer = Customer.objects.get(name='Khách của A')
        self.assertEqual(customer.company, self.company_a)

    def test_message_company_filled_even_when_created_without_it(self):
        message = Message.objects.create(session_id='web:bbb', direction='out', text='trả lời')
        self.assertEqual(message.company, self.company_b)

    # ----- view danh sách -----

    def test_customer_list_hides_other_company(self):
        self.login_as(self.user_a)
        response = self.client.get('/customers/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Khách của A')
        self.assertNotContains(response, 'Khách của B')

    def test_queue_counts_only_own_company(self):
        self.login_as(self.user_a)
        response = self.client.get('/queue/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['queue_total'], 1)
        self.assertEqual(list(response.context['queue_items']), [self.conv_a])

    def test_overview_counts_only_own_company(self):
        self.login_as(self.user_a)
        response = self.client.get('/overview/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_conversations'], 1)
        self.assertEqual(response.context['customers_total'], 1)

    # ----- view chi tiết: không đoán được id của công ty khác -----

    def test_conversation_detail_of_other_company_returns_404(self):
        self.login_as(self.user_a)

        own = self.client.get(f'/c/{self.conv_a.session_id}')
        other = self.client.get(f'/c/{self.conv_b.session_id}')

        self.assertEqual(own.status_code, 200)
        self.assertEqual(other.status_code, 404)

    def test_customer_detail_of_other_company_returns_404(self):
        self.login_as(self.user_a)
        customer_b = Customer.objects.get(name='Khách của B')

        response = self.client.get(f'/customer/{customer_b.id}/')

        self.assertEqual(response.status_code, 404)

    # ----- user chưa được gán công ty -----

    def test_user_without_company_is_blocked_from_data_pages(self):
        self.login_as(self.orphan)

        for path in ('/overview/', '/queue/', '/customers/', '/statistics/'):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 302, path)
                self.assertEqual(urlparse(response['Location']).path, '/login/', path)

    def test_superuser_still_sees_every_company(self):
        superuser = User.objects.create_superuser(username='root', email='', password='pw-r-12345')
        self.login_as(superuser)

        response = self.client.get('/queue/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['queue_total'], 2)

    # ----- API bằng bearer token -----

    def test_api_conversations_scoped_to_token_company(self):
        token = ApiToken.objects.create(name='token-a', company=self.company_a, token='tok-a-123')

        response = self.client.get(
            '/api_dashboard/conversations/',
            HTTP_AUTHORIZATION=f'Bearer {token.token}',
        )

        self.assertEqual(response.status_code, 200)
        sessions = {item['session_id'] for item in response.json()['conversations']}
        self.assertEqual(sessions, {'web:aaa'})

    def test_api_customers_scoped_to_token_company(self):
        token = ApiToken.objects.create(name='token-b', company=self.company_b, token='tok-b-123')

        response = self.client.get(
            '/api_dashboard/customers/',
            HTTP_AUTHORIZATION=f'Bearer {token.token}',
        )

        self.assertEqual(response.status_code, 200)
        names = {item.get('name') for item in response.json()['customers']}
        self.assertEqual(names, {'Khách của B'})

    # ----- bot config tách theo công ty -----

    def test_bot_config_name_can_repeat_across_companies(self):
        BotConfig.objects.create(company=self.company_a, name='Default Bot', channel='web')
        BotConfig.objects.create(company=self.company_b, name='Default Bot', channel='web')

        self.assertEqual(BotConfig.objects.filter(name='Default Bot').count(), 2)

    def test_bot_instructions_use_own_account_prompt(self):
        from core.bot_context import build_bot_instructions

        BotConfig.objects.create(
            company=self.company_a, owner=self.user_a,
            name='Default Bot', channel='web', prompt='PROMPT CỦA A',
        )
        user_b = User.objects.create_user(username='user-b', password='pw-b-12345')
        UserRole.objects.create(user=user_b, company=self.company_b, role='admin')
        BotConfig.objects.create(
            company=self.company_b, owner=user_b,
            name='Default Bot', channel='web', prompt='PROMPT CỦA B',
        )

        instructions_a = build_bot_instructions('xin chào', owner=self.user_a)

        self.assertIn('PROMPT CỦA A', instructions_a)
        self.assertNotIn('PROMPT CỦA B', instructions_a)


class IndustryPackTests(TestCase):
    """Kiểm tra schema và cách chọn bộ intent theo lĩnh vực."""

    VALID_ACTIONS = {'bot_reply', 'ask_clarification', 'human_handoff', 'create_lead', 'ignore'}

    def setUp(self):
        self.company = Company.objects.create(name='Nha khoa Sao Mai', code='NKSM', slug='nksm')
        self.user = User.objects.create_user(username='owner', password='pw-owner-123')
        UserRole.objects.create(user=self.user, company=self.company, role='admin')

    # ----- schema của toàn bộ pack -----

    def test_every_pack_has_valid_schema(self):
        from core.intent_studio import load_packs

        packs = load_packs()
        self.assertGreaterEqual(len(packs), 5, 'cần ít nhất 5 lĩnh vực')

        for slug, pack in packs.items():
            with self.subTest(pack=slug):
                for field in ('slug', 'label', 'persona', 'intents'):
                    self.assertIn(field, pack)
                self.assertEqual(pack['slug'], slug)
                self.assertIn('{company_name}', pack['persona'])

                keys = [intent['key'] for intent in pack['intents']]
                self.assertEqual(len(keys), len(set(keys)), f'{slug} có key trùng')

                for intent in pack['intents']:
                    self.assertIn(intent['action_type'], self.VALID_ACTIONS)
                    self.assertIsInstance(intent.get('required_entities', []), list)
                    self.assertGreaterEqual(
                        len(intent.get('examples') or []), 5,
                        f"{slug}.{intent['key']} cần tối thiểu 5 ví dụ để nhận diện được",
                    )

    def test_pack_examples_are_unique_within_intent(self):
        from core.intent_studio import load_packs

        for slug, pack in load_packs().items():
            for intent in pack['intents']:
                examples = intent.get('examples') or []
                with self.subTest(pack=slug, intent=intent['key']):
                    self.assertEqual(len(examples), len(set(examples)))

    # ----- chấm điểm lĩnh vực -----

    def test_scoring_ranks_all_packs_not_just_first_match(self):
        from core.intent_studio import score_packs

        ranking = score_packs('Tôi mở phòng khám nha khoa, khách hỏi giá niềng răng')

        self.assertTrue(ranking)
        self.assertEqual(ranking[0]['slug'], 'healthcare')
        self.assertGreater(ranking[0]['score'], 0)

    def test_scoring_prefers_more_specific_match(self):
        from core.intent_studio import score_packs

        ranking = score_packs('Cửa hàng bán điện thoại iPhone chính hãng trả góp')

        self.assertEqual(ranking[0]['slug'], 'mobile_retail')

    def test_unknown_industry_still_returns_usable_intents(self):
        from core.intent_studio import suggest_intents

        payload = suggest_intents('Tôi nuôi và bán cá cảnh thủy sinh')

        self.assertEqual(payload['domain'], 'general')
        self.assertGreaterEqual(len(payload['intents']), 3)
        self.assertTrue(any(i['action_type'] == 'human_handoff' for i in payload['intents']))

    def test_specialised_pack_is_merged_with_baseline_intents(self):
        from core.intent_studio import suggest_intents

        payload = suggest_intents(industry='healthcare')
        keys = {intent['key'] for intent in payload['intents']}

        self.assertIn('appointment_booking', keys)   # của lĩnh vực
        self.assertIn('human_support', keys)          # intent nền

    # ----- áp pack cho công ty -----

    def test_apply_pack_creates_draft_intents_and_records_industry(self):
        from core.intent_studio import apply_industry_pack, scope_for

        scope = scope_for(self.user)
        result = apply_industry_pack(scope, self.user, 'healthcare', company=self.company)
        self.company.refresh_from_db()

        self.assertEqual(scope.industry, 'healthcare')
        self.assertEqual(scope.intents().count(), len(result['created']))
        self.assertTrue(
            all(i.status == CompanyIntent.STATUS_DRAFT for i in scope.intents()),
            'intent sinh tự động phải ở trạng thái nháp để người dùng review',
        )
        self.assertIn('industry', self.company.onboarding_state['steps'])

    def test_apply_pack_is_idempotent(self):
        from core.intent_studio import apply_industry_pack, scope_for

        scope = scope_for(self.user)
        apply_industry_pack(scope, self.user, 'healthcare')
        first = scope.intents().count()
        apply_industry_pack(scope, self.user, 'healthcare')

        self.assertEqual(scope.intents().count(), first)

    def test_apply_pack_rejects_unknown_slug(self):
        from core.intent_studio import apply_industry_pack, scope_for

        with self.assertRaises(ValueError):
            apply_industry_pack(scope_for(self.user), self.user, 'khong-ton-tai')

    def test_intents_are_scoped_per_account(self):
        from core.intent_studio import apply_industry_pack, scope_for

        stranger = User.objects.create_user(username='pho-owner', password='pw-pho-12345')
        mine = scope_for(self.user)
        theirs = scope_for(stranger)
        apply_industry_pack(mine, self.user, 'healthcare')
        apply_industry_pack(theirs, stranger, 'restaurant')

        self.assertEqual({i.domain for i in mine.intents()}, {'healthcare'})
        self.assertEqual({i.domain for i in theirs.intents()}, {'restaurant'})

    def test_persona_is_rendered_with_the_page_name(self):
        """Persona xưng bằng tên Page, vì đó là cái khách nhìn thấy khi nhắn tin."""
        from core.facebook_models import FacebookPage
        from core.intent_studio import render_persona, scope_for

        page = FacebookPage.objects.create(
            user=self.user, company=self.company,
            page_id='900000000000001', page_name='Nha khoa Sao Mai',
            app_id='app-id', app_secret='app-secret',
        )
        persona = render_persona('healthcare', scope_for(self.user, page))

        self.assertIn('Nha khoa Sao Mai', persona)
        self.assertNotIn('{company_name}', persona)

    # ----- ví dụ dày đủ để matcher nhận ra câu thật -----

    def test_matcher_recognises_real_sentence_after_applying_pack(self):
        from core.intent_studio import apply_industry_pack, scope_for, test_text

        scope = scope_for(self.user)
        apply_industry_pack(scope, self.user, 'healthcare')

        result = test_text(scope, 'cho em đặt lịch khám vào chiều mai')

        self.assertTrue(result['matched'])
        self.assertEqual(result['intent']['key'], 'appointment_booking')

    # ----- endpoint -----

    def test_apply_pack_endpoint_creates_intents(self):
        self.client.force_login(self.user)

        response = self.client.post(
            '/api_dashboard/intents/apply-pack/',
            data=json.dumps({'slug': 'restaurant'}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body['ok'])
        self.assertEqual(body['industry'], 'restaurant')
        self.assertGreater(body['saved'], 0)
        # Không gắn Page nên persona xưng bằng tên tài khoản.
        self.assertNotIn('{company_name}', body['persona'])

    def test_apply_pack_endpoint_writes_only_to_the_callers_own_catalog(self):
        """
        Vai trò trong công ty không còn chặn được thao tác intent, vì catalog
        khoá theo tài khoản: người khác áp pack là áp vào bộ của chính họ.
        """
        from core.intent_studio import scope_for

        viewer = User.objects.create_user(username='viewer', password='pw-viewer-123')
        UserRole.objects.create(user=viewer, company=self.company, role='viewer')
        self.client.force_login(viewer)

        response = self.client.post(
            '/api_dashboard/intents/apply-pack/',
            data=json.dumps({'slug': 'restaurant'}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(scope_for(viewer).intents().exists())
        self.assertFalse(scope_for(self.user).intents().exists())


class OnboardingChecklistTests(TestCase):
    """Checklist thiết lập phải phản ánh dữ liệu thật, không chỉ đọc cờ đã lưu."""

    def setUp(self):
        self.company = Company.objects.create(name='Quán Cơm Tấm', code='CT', slug='comtam')
        self.user = User.objects.create_user(username='chu-quan', password='pw-quan-123')
        UserRole.objects.create(user=self.user, company=self.company, role='admin')
        self.client = Client()

    # ----- tính trạng thái từ dữ liệu -----

    def test_new_company_has_nothing_done(self):
        from core.onboarding import build_checklist

        checklist = build_checklist(self.company)

        self.assertEqual(checklist['done_count'], 0)
        self.assertEqual(checklist['percent'], 0)
        self.assertFalse(checklist['completed'])
        self.assertEqual(checklist['next_step']['key'], 'industry')

    def test_choosing_industry_completes_first_step(self):
        from core.intent_studio import apply_industry_pack, scope_for
        from core.onboarding import build_checklist

        apply_industry_pack(scope_for(self.user), self.user, 'restaurant', company=self.company)
        checklist = build_checklist(self.company)

        industry_step = checklist['steps'][0]
        self.assertTrue(industry_step['done'])
        self.assertEqual(industry_step['detail'], 'Nhà hàng & F&B')
        self.assertEqual(checklist['next_step']['key'], 'intents')

    def test_draft_intents_do_not_count_as_published(self):
        from core.intent_studio import apply_industry_pack, publish_catalog, scope_for
        from core.onboarding import build_checklist

        apply_industry_pack(scope_for(self.user), self.user, 'restaurant', company=self.company)
        intents_step = build_checklist(self.company)['steps'][1]
        self.assertFalse(intents_step['done'], 'bản nháp chưa publish thì chưa tính là xong')
        self.assertIn('chờ publish', intents_step['detail'])

        publish_catalog(scope_for(self.user), self.user)
        intents_step = build_checklist(self.company)['steps'][1]
        self.assertTrue(intents_step['done'])
        self.assertIn('đang áp dụng', intents_step['detail'])

    def test_knowledge_step_needs_a_ready_document(self):
        from core.onboarding import build_checklist

        config = BotConfig.objects.create(company=self.company, name='Bot', channel='web')
        BotDocument.objects.create(
            company=self.company, bot_config=config, name='Bảng giá', processing_status='pending'
        )
        self.assertFalse(build_checklist(self.company)['steps'][2]['done'])

        BotDocument.objects.create(
            company=self.company, bot_config=config, name='Menu', processing_status='ready'
        )
        step = build_checklist(self.company)['steps'][2]
        self.assertTrue(step['done'])
        self.assertEqual(step['detail'], '1 tài liệu sẵn sàng')

    def test_knowledge_step_shows_industry_specific_hints(self):
        from core.intent_studio import apply_industry_pack, scope_for
        from core.onboarding import build_checklist

        apply_industry_pack(scope_for(self.user), self.user, 'restaurant', company=self.company)
        hints = build_checklist(self.company)['steps'][2]['hints']

        self.assertTrue(any('Thực đơn' in hint for hint in hints))

    def test_channel_step_counts_web_widget_conversation(self):
        from core.onboarding import build_checklist

        self.assertFalse(build_checklist(self.company)['steps'][4]['done'])

        Conversation.objects.create(
            company=self.company, session_id='web:khach-1', channel='web', user_id='khach-1'
        )
        step = build_checklist(self.company)['steps'][4]
        self.assertTrue(step['done'])
        self.assertIn('widget web', step['detail'])

    def test_data_of_another_company_does_not_count(self):
        from core.onboarding import build_checklist

        other = Company.objects.create(name='Quán khác', code='QK', slug='quankhac')
        Conversation.objects.create(
            company=other, session_id='web:khac', channel='web', user_id='khac'
        )

        self.assertFalse(build_checklist(self.company)['steps'][4]['done'])

    # ----- bước không suy được từ dữ liệu -----

    def test_test_bot_step_uses_stored_flag(self):
        from core.onboarding import build_checklist, mark_step

        self.assertFalse(build_checklist(self.company)['steps'][3]['done'])

        mark_step(self.company, 'test_bot')
        self.assertTrue(build_checklist(self.company)['steps'][3]['done'])

    # ----- điều hướng sau đăng nhập -----

    def test_login_sends_unfinished_company_to_checklist(self):
        response = self.client.post(
            '/login/', {'username': 'chu-quan', 'password': 'pw-quan-123'}
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlparse(response['Location']).path, '/bat-dau/')

    def test_dismissing_checklist_restores_normal_login_redirect(self):
        from core.onboarding import set_dismissed

        set_dismissed(self.company, True)
        response = self.client.post(
            '/login/', {'username': 'chu-quan', 'password': 'pw-quan-123'}
        )

        self.assertEqual(urlparse(response['Location']).path, '/comtam/')

    def test_completed_company_is_not_redirected(self):
        from core.onboarding import should_redirect_to_onboarding

        self.company.onboarding_completed_at = timezone.now()
        self.company.save(update_fields=['onboarding_completed_at'])

        self.assertFalse(should_redirect_to_onboarding(self.company))

    # ----- trang checklist -----

    def test_hub_renders_progress_and_next_step(self):
        from core.intent_studio import apply_industry_pack, scope_for

        apply_industry_pack(scope_for(self.user), self.user, 'restaurant', company=self.company)
        self.client.force_login(self.user)

        response = self.client.get('/bat-dau/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['checklist']['done_count'], 1)
        self.assertContains(response, 'Xem lại &amp; publish bộ intent')
        self.assertContains(response, '1/5')

    def test_hub_blocks_user_without_company(self):
        orphan = User.objects.create_user(username='khong-cty', password='pw-orphan-123')
        self.client.force_login(orphan)

        response = self.client.get('/bat-dau/')

        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlparse(response['Location']).path, '/login/')

    def test_dismiss_endpoint_sets_flag(self):
        self.client.force_login(self.user)

        response = self.client.post('/bat-dau/bo-qua/')
        self.company.refresh_from_db()

        self.assertEqual(response.status_code, 302)
        self.assertTrue(self.company.onboarding_state.get('dismissed'))

    def test_hub_marks_completion_once_all_steps_done(self):
        from core.intent_studio import apply_industry_pack, publish_catalog, scope_for
        from core.onboarding import mark_step

        apply_industry_pack(scope_for(self.user), self.user, 'restaurant', company=self.company)
        publish_catalog(scope_for(self.user), self.user)
        config = BotConfig.objects.create(company=self.company, name='Bot', channel='web')
        BotDocument.objects.create(
            company=self.company, bot_config=config, name='Menu', processing_status='ready'
        )
        mark_step(self.company, 'test_bot')
        Conversation.objects.create(
            company=self.company, session_id='web:k', channel='web', user_id='k'
        )

        self.client.force_login(self.user)
        response = self.client.get('/bat-dau/')
        self.company.refresh_from_db()

        self.assertTrue(response.context['checklist']['completed'])
        self.assertIsNotNone(self.company.onboarding_completed_at)


class OnboardingSuperuserAccessTests(TestCase):
    """Superuser là chủ doanh nghiệp lúc setup — vẫn phải xem được checklist."""

    def setUp(self):
        self.company = Company.objects.create(name='Cty Chủ', code='CC', slug='ctychu')
        self.owner = User.objects.create_superuser(
            username='chu-doanh-nghiep', email='chu@example.com', password='pw-chu-12345'
        )
        UserRole.objects.create(user=self.owner, company=self.company, role='admin')
        self.client = Client()

    def test_superuser_with_company_sees_checklist(self):
        self.client.force_login(self.owner)

        response = self.client.get('/bat-dau/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['company'], self.company)

    def test_superuser_without_company_goes_to_admin_console(self):
        loner = User.objects.create_superuser(
            username='root-only', email='root@example.com', password='pw-root-12345'
        )
        self.client.force_login(loner)

        response = self.client.get('/bat-dau/')

        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlparse(response['Location']).path, '/admin-console/')

    def test_superuser_can_dismiss_checklist(self):
        self.client.force_login(self.owner)

        self.client.post('/bat-dau/bo-qua/')
        self.company.refresh_from_db()

        self.assertTrue(self.company.onboarding_state.get('dismissed'))


class EmailIdentityTests(TestCase):
    """Email là danh tính: username luôn bằng email, không trùng, đăng nhập bằng email."""

    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.client = Client()

    # ----- tạo tài khoản -----

    def test_create_user_sets_username_to_email(self):
        from core.accounts import create_user_by_email

        user = create_user_by_email('Nhan.Vien@Congty.VN', password='pw-nv-12345')

        self.assertEqual(user.username, 'nhan.vien@congty.vn')
        self.assertEqual(user.email, 'nhan.vien@congty.vn')

    def test_create_user_without_password_can_only_use_google(self):
        from core.accounts import create_user_by_email

        user = create_user_by_email('moi@congty.vn')

        self.assertFalse(user.has_usable_password())

    def test_duplicate_email_is_rejected_regardless_of_case(self):
        from core.accounts import EmailAlreadyUsed, create_user_by_email

        create_user_by_email('trung@congty.vn')

        with self.assertRaises(EmailAlreadyUsed):
            create_user_by_email('TRUNG@congty.vn')

    def test_invalid_email_is_rejected(self):
        from core.accounts import InvalidEmail, create_user_by_email

        for bad in ('', '   ', 'khong-phai-email', 'a@', '@b.vn'):
            with self.subTest(email=bad):
                with self.assertRaises(InvalidEmail):
                    create_user_by_email(bad)

    def test_email_longer_than_username_field_is_rejected(self):
        from core.accounts import InvalidEmail, create_user_by_email

        with self.assertRaises(InvalidEmail):
            create_user_by_email('x' * 145 + '@congty.vn')

    # ----- ràng buộc ở tầng DB -----

    def test_database_blocks_duplicate_email_even_bypassing_helpers(self):
        from django.db import IntegrityError, transaction

        User.objects.create_user(username='a@congty.vn', email='a@congty.vn')

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                User.objects.create_user(username='khac', email='A@Congty.vn')

    def test_empty_emails_are_still_allowed_for_legacy_accounts(self):
        User.objects.create_user(username='cu-1', email='')
        User.objects.create_user(username='cu-2', email='')

        self.assertEqual(User.objects.filter(email='').count(), 2)

    # ----- tra cứu -----

    def test_lookup_is_case_insensitive(self):
        from core.accounts import create_user_by_email, get_user_by_email

        create_user_by_email('Tim@Congty.vn')

        self.assertIsNotNone(get_user_by_email('tim@congty.VN'))
        self.assertIsNotNone(get_user_by_email('  TIM@congty.vn  '))

    def test_lookup_skips_inactive_user_by_default(self):
        from core.accounts import create_user_by_email, get_user_by_email

        user = create_user_by_email('nghi@congty.vn')
        user.is_active = False
        user.save(update_fields=['is_active'])

        self.assertIsNone(get_user_by_email('nghi@congty.vn'))
        self.assertIsNotNone(get_user_by_email('nghi@congty.vn', active_only=False))

    # ----- đăng nhập bằng mật khẩu -----

    def test_password_login_with_email(self):
        from core.accounts import create_user_by_email

        company = Company.objects.create(name='Cty Email', code='CE', slug='ctyemail')
        user = create_user_by_email('dangnhap@congty.vn', password='pw-dn-12345')
        UserRole.objects.create(user=user, company=company, role='admin')

        response = self.client.post(
            '/login/', {'username': 'dangnhap@congty.vn', 'password': 'pw-dn-12345'}
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(int(self.client.session['_auth_user_id']), user.pk)

    def test_password_login_email_is_case_insensitive(self):
        from core.accounts import create_user_by_email

        user = create_user_by_email('Hoa.Thuong@Congty.vn', password='pw-ht-12345')

        self.client.post(
            '/login/', {'username': 'HOA.THUONG@CONGTY.VN', 'password': 'pw-ht-12345'}
        )

        self.assertEqual(int(self.client.session['_auth_user_id']), user.pk)

    def test_wrong_password_is_rejected(self):
        from core.accounts import create_user_by_email

        create_user_by_email('sai@congty.vn', password='pw-dung-12345')

        self.client.post('/login/', {'username': 'sai@congty.vn', 'password': 'pw-sai-12345'})

        self.assertNotIn('_auth_user_id', self.client.session)

    def test_legacy_account_without_email_can_still_log_in_by_username(self):
        """Không khoá ngoài quản trị viên cũ chưa có email."""
        user = User.objects.create_user(username='legacy-admin', email='')
        user.set_password('pw-legacy-12345')
        user.save()

        self.client.post('/login/', {'username': 'legacy-admin', 'password': 'pw-legacy-12345'})

        self.assertEqual(int(self.client.session['_auth_user_id']), user.pk)

    def test_django_admin_accepts_email_and_system_password(self):
        from core.accounts import create_user_by_email

        user = create_user_by_email(
            'django-admin@congty.vn',
            password='pw-admin-12345',
            is_staff=True,
            is_superuser=True,
        )

        response = self.client.post('/admin/login/', {
            'username': 'DJANGO-ADMIN@CONGTY.VN',
            'password': 'pw-admin-12345',
            'next': '/admin/',
        })

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/admin/')
        self.assertEqual(int(self.client.session['_auth_user_id']), user.pk)

    def test_django_admin_login_explains_google_password(self):
        response = self.client.get('/admin/login/')

        self.assertContains(response, 'Tiếp tục bằng Google')
        self.assertContains(response, 'Không nhập mật khẩu Google')
        self.assertContains(response, 'name=\"next\" value=\"/admin/\"', html=False)

    def test_google_and_password_resolve_to_the_same_account(self):
        from core.accounts import create_user_by_email
        from core.auth_backends import GoogleOAuthBackend

        user = create_user_by_email('mot@congty.vn', password='pw-mot-12345')

        self.assertEqual(GoogleOAuthBackend().authenticate(None, google_email='MOT@congty.vn'), user)

    # ----- đổi email -----

    def test_changing_email_keeps_username_in_sync(self):
        from core.accounts import change_user_email, create_user_by_email

        user = create_user_by_email('cu@congty.vn')
        change_user_email(user, 'Moi@Congty.vn')
        user.refresh_from_db()

        self.assertEqual(user.username, 'moi@congty.vn')
        self.assertEqual(user.email, 'moi@congty.vn')

    def test_changing_to_an_email_in_use_is_rejected(self):
        from core.accounts import EmailAlreadyUsed, change_user_email, create_user_by_email

        create_user_by_email('nguoi-a@congty.vn')
        user_b = create_user_by_email('nguoi-b@congty.vn')

        with self.assertRaises(EmailAlreadyUsed):
            change_user_email(user_b, 'NGUOI-A@congty.vn')


class GrantAccessCommandTests(TestCase):
    """Lệnh cấp quyền phải là đường duy nhất để onboard người mới."""

    def run_command(self, *args):
        out = StringIO()
        call_command('grant_access', *args, stdout=out)
        return out.getvalue()

    def test_creates_superuser_without_company(self):
        from core.accounts import get_user_by_email

        output = self.run_command('sep@arar.vn', '--superuser')
        user = get_user_by_email('sep@arar.vn')

        self.assertTrue(user.is_superuser)
        self.assertEqual(user.username, 'sep@arar.vn')
        self.assertIn('/admin-console/', output)

    def test_creates_company_and_assigns_admin(self):
        from core.accounts import get_user_by_email

        output = self.run_command(
            'chu@congty.vn', '--company', 'cty-moi', '--company-name', 'Công ty Mới',
            '--create-company', '--role', 'admin',
        )
        user = get_user_by_email('chu@congty.vn')
        company = Company.objects.get(slug='cty-moi')

        self.assertEqual(company.name, 'Công ty Mới')
        self.assertTrue(UserRole.objects.filter(user=user, company=company, role='admin').exists())
        # Công ty mới chưa thiết lập gì nên vào thẳng checklist.
        self.assertIn('/bat-dau/', output)

    def test_new_account_can_only_use_google_by_default(self):
        from core.accounts import get_user_by_email

        self.run_command('nv@congty.vn', '--company', 'c2', '--create-company')

        self.assertFalse(get_user_by_email('nv@congty.vn').has_usable_password())

    def test_password_option_enables_password_login(self):
        from core.accounts import get_user_by_email

        self.run_command('duphong@arar.vn', '--superuser', '--password', 'pw-dp-12345')

        self.assertTrue(get_user_by_email('duphong@arar.vn').check_password('pw-dp-12345'))

    def test_refuses_unknown_company_without_create_flag(self):
        with self.assertRaises(CommandError):
            self.run_command('ai@congty.vn', '--company', 'khong-co')

    def test_rejects_invalid_email(self):
        with self.assertRaises(CommandError):
            self.run_command('khong-phai-email', '--superuser')

    def test_is_idempotent_and_can_change_role(self):
        from core.accounts import get_user_by_email

        self.run_command('nv2@congty.vn', '--company', 'c3', '--create-company', '--role', 'agent')
        self.run_command('nv2@congty.vn', '--company', 'c3', '--role', 'manager')

        user = get_user_by_email('nv2@congty.vn')
        roles = UserRole.objects.filter(user=user)
        self.assertEqual(roles.count(), 1, 'không được nhân bản vai trò')
        self.assertEqual(roles.first().role, 'manager')

    def test_can_revoke_superuser(self):
        from core.accounts import get_user_by_email

        self.run_command('tam@arar.vn', '--superuser')
        self.run_command('tam@arar.vn', '--no-superuser')

        self.assertFalse(get_user_by_email('tam@arar.vn').is_superuser)

    def test_superuser_and_no_superuser_together_is_rejected(self):
        with self.assertRaises(CommandError):
            self.run_command('mau@arar.vn', '--superuser', '--no-superuser')

    def test_legacy_username_commands_are_disabled(self):
        for name in ('create_users', 'create_company_user'):
            with self.subTest(command=name):
                with self.assertRaises(CommandError) as ctx:
                    call_command(name, '--username', 'ai-do', stdout=StringIO())
                self.assertIn('grant_access', str(ctx.exception))


class BotConfigPageTests(TestCase):
    """Cấu hình bot phải tách theo công ty — lỗi cũ là mọi công ty dùng chung một prompt."""

    def setUp(self):
        self.client = Client()
        self.company_a = Company.objects.create(name='Công ty A', code='CTA', slug='cong-ty-a')
        self.company_b = Company.objects.create(name='Công ty B', code='CTB', slug='cong-ty-b')

        self.manager = User.objects.create_user('manager-a', 'manager-a@x.vn', 'pw12345')
        UserRole.objects.create(user=self.manager, company=self.company_a, role='manager', is_active=True)
        self.agent = User.objects.create_user('agent-a', 'agent-a@x.vn', 'pw12345')
        UserRole.objects.create(user=self.agent, company=self.company_a, role='agent', is_active=True)

        self.bot_a = BotConfig.objects.create(company=self.company_a, name='Bot A', channel='web', prompt='A')
        self.bot_b = BotConfig.objects.create(company=self.company_b, name='Bot B', channel='web', prompt='B')

    def test_page_only_lists_own_company_bots(self):
        self.client.force_login(self.manager)
        response = self.client.get('/settings/')
        self.assertEqual(response.status_code, 200)
        names = {bot['name'] for bot in response.context['bots']}
        self.assertEqual(names, {'Bot A'})

    def test_cannot_update_other_company_bot(self):
        self.client.force_login(self.manager)
        response = self.client.post(
            f'/api_dashboard/bot/{self.bot_b.id}/update/',
            data=json.dumps({'prompt': 'chiếm quyền'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 404)
        self.bot_b.refresh_from_db()
        self.assertEqual(self.bot_b.prompt, 'B')

    def test_agent_cannot_change_prompt(self):
        self.client.force_login(self.agent)
        response = self.client.post(
            f'/api_dashboard/bot/{self.bot_a.id}/update/',
            data=json.dumps({'prompt': 'agent sửa'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 403)
        self.bot_a.refresh_from_db()
        self.assertEqual(self.bot_a.prompt, 'A')

    def test_manager_can_update_prompt(self):
        self.client.force_login(self.manager)
        response = self.client.post(
            f'/api_dashboard/bot/{self.bot_a.id}/update/',
            data=json.dumps({'prompt': 'prompt mới', 'name': 'Bot A', 'is_active': True}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        self.bot_a.refresh_from_db()
        self.assertEqual(self.bot_a.prompt, 'prompt mới')

    def test_cannot_delete_last_bot(self):
        self.client.force_login(self.manager)
        response = self.client.post(f'/api_dashboard/bot/{self.bot_a.id}/delete/')
        self.assertEqual(response.status_code, 400)
        self.assertTrue(BotConfig.objects.filter(pk=self.bot_a.pk).exists())

    def test_two_companies_can_use_the_same_bot_name(self):
        BotConfig.objects.create(company=self.company_b, name='Bot A', channel='web')
        self.assertEqual(BotConfig.objects.filter(name='Bot A').count(), 2)


class KnowledgeHubTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.company = Company.objects.create(name='Kho A', code='KHOA', slug='kho-a')
        self.other = Company.objects.create(name='Kho B', code='KHOB', slug='kho-b')
        self.manager = User.objects.create_user('kho-manager', 'kho@x.vn', 'pw12345')
        UserRole.objects.create(user=self.manager, company=self.company, role='manager', is_active=True)
        self.bot = BotConfig.objects.create(company=self.company, name='Bot', channel='web')
        self.client.force_login(self.manager)

    def test_add_plain_text_note_becomes_ready_immediately(self):
        response = self.client.post('/api_dashboard/knowledge/create/', {
            'name': 'Chính sách bảo hành',
            'text': 'Bảo hành 12 tháng cho toàn bộ máy chính hãng.',
        })
        self.assertEqual(response.status_code, 200)
        document = BotDocument.objects.get(company=self.company)
        self.assertEqual(document.type, 'text')
        self.assertEqual(document.processing_status, 'ready')
        self.assertIn('Bảo hành 12 tháng', document.extracted_text)

    def test_cannot_touch_other_company_document(self):
        foreign = BotDocument.objects.create(company=self.other, name='Của người khác', type='text')
        response = self.client.post(f'/api_dashboard/knowledge/{foreign.id}/delete/')
        self.assertEqual(response.status_code, 404)
        self.assertTrue(BotDocument.objects.filter(pk=foreign.pk).exists())

    def test_retrieval_preview_returns_matching_chunk(self):
        BotDocument.objects.create(
            company=self.company, bot_config=self.bot, name='FAQ', type='text',
            extracted_text='Phí giao hàng nội thành là 20.000 đồng cho mọi đơn.',
            processing_status='ready', is_active=True,
        )
        response = self.client.post(
            '/api_dashboard/knowledge/search/',
            data=json.dumps({'question': 'phí giao hàng bao nhiêu'}),
            content_type='application/json',
        )
        payload = response.json()
        self.assertTrue(payload['ok'])
        self.assertTrue(payload['hits'])
        self.assertIn('giao hàng', payload['hits'][0]['excerpt'])

    def test_rejects_unsupported_upload_extension(self):
        upload = SimpleUploadedFile('virus.exe', b'binary', content_type='application/octet-stream')
        response = self.client.post('/api_dashboard/knowledge/create/', {'file': upload})
        self.assertEqual(response.status_code, 400)
        self.assertIn('.exe', response.json()['error'])


class AutomationEngineTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Auto', code='AUTO', slug='auto')
        self.conversation = Conversation.objects.create(
            company=self.company, session_id='web:auto1', channel='web', user_id='auto1',
        )

    def _rule(self, **kwargs):
        from .models import AutomationRule

        defaults = {
            'company': self.company,
            'name': 'Luật thử',
            'trigger': 'message_in',
            'conditions': [{'field': 'message_text', 'op': 'contains', 'value': 'mua'}],
            'actions': [{'type': 'add_label', 'label': 'Lead nóng'}],
        }
        defaults.update(kwargs)
        return AutomationRule.objects.create(**defaults)

    def test_matching_rule_applies_action_and_logs_run(self):
        from .automation import run_automations
        from .models import AutomationRun

        rule = self._rule()
        message = Message.objects.create(
            session_id=self.conversation.session_id, direction='in', type='text',
            text='Mình muốn mua máy này', ts=timezone.now(),
        )
        runs = run_automations('message_in', self.conversation, message=message)

        self.conversation.refresh_from_db()
        self.assertIn('Lead nóng', self.conversation.tags)
        self.assertEqual(len(runs), 1)
        self.assertEqual(AutomationRun.objects.filter(rule=rule).count(), 1)

    def test_non_matching_rule_does_nothing(self):
        from .automation import run_automations

        self._rule()
        message = Message.objects.create(
            session_id=self.conversation.session_id, direction='in', type='text',
            text='Cho hỏi địa chỉ cửa hàng', ts=timezone.now(),
        )
        self.assertEqual(run_automations('message_in', self.conversation, message=message), [])
        self.conversation.refresh_from_db()
        self.assertEqual(self.conversation.tags, [])

    def test_rule_never_runs_on_another_company_conversation(self):
        from .automation import run_automations

        self._rule()
        other_company = Company.objects.create(name='Khác', code='KHAC1', slug='khac')
        foreign = Conversation.objects.create(
            company=other_company, session_id='web:foreign', channel='web', user_id='foreign',
        )
        message = Message.objects.create(
            session_id=foreign.session_id, direction='in', type='text',
            text='muốn mua hàng', ts=timezone.now(),
        )
        self.assertEqual(run_automations('message_in', foreign, message=message), [])

    def test_broken_action_is_recorded_but_does_not_raise(self):
        from .automation import run_automations
        from .models import AutomationRun

        self._rule(actions=[{'type': 'assign_agent', 'assignee': ''}])
        message = Message.objects.create(
            session_id=self.conversation.session_id, direction='in', type='text',
            text='muốn mua', ts=timezone.now(),
        )
        run_automations('message_in', self.conversation, message=message)
        run = AutomationRun.objects.get()
        self.assertFalse(run.results[0]['ok'])

    def test_stop_after_match_skips_later_rules(self):
        from .automation import run_automations

        self._rule(name='Đầu tiên', priority=1, stop_after_match=True)
        self._rule(name='Thứ hai', priority=2, actions=[{'type': 'add_label', 'label': 'Không nên có'}])
        message = Message.objects.create(
            session_id=self.conversation.session_id, direction='in', type='text',
            text='muốn mua', ts=timezone.now(),
        )
        run_automations('message_in', self.conversation, message=message)

        self.conversation.refresh_from_db()
        self.assertIn('Lead nóng', self.conversation.tags)
        self.assertNotIn('Không nên có', self.conversation.tags)

    def test_handoff_action_switches_mode_to_human(self):
        from .automation import run_automations

        self._rule(actions=[{'type': 'handoff_human', 'reason': 'Khách đòi gặp người'}])
        message = Message.objects.create(
            session_id=self.conversation.session_id, direction='in', type='text',
            text='cho mình mua hàng', ts=timezone.now(),
        )
        run_automations('message_in', self.conversation, message=message)

        self.conversation.refresh_from_db()
        self.assertEqual(self.conversation.mode, 'human')
        self.assertTrue(self.conversation.first_escalated_to_human_at)

    def test_normalize_drops_unknown_fields_and_actions(self):
        from .automation import normalize_actions, normalize_conditions

        conditions = normalize_conditions([
            {'field': 'message_text', 'op': 'contains', 'value': 'x'},
            {'field': 'khong_ton_tai', 'op': 'contains', 'value': 'y'},
            {'field': 'channel', 'op': 'khong_ton_tai', 'value': 'z'},
        ])
        self.assertEqual(len(conditions), 1)
        self.assertEqual(normalize_actions([{'type': 'rm -rf'}]), [])


class IntentStudioCrudTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.company = Company.objects.create(name='Intent Co', code='INTCO', slug='intent-co')
        self.manager = User.objects.create_user('intent-manager', 'im@x.vn', 'pw12345')
        UserRole.objects.create(user=self.manager, company=self.company, role='manager', is_active=True)
        self.client.force_login(self.manager)
        # Catalog khoá theo tài khoản, không theo công ty nữa.
        self.scope = {'owner': self.manager, 'facebook_page': None}

    def _create_intent(self, **overrides):
        payload = {
            'name': 'Hỏi phí giao hàng',
            'action_type': 'bot_reply',
            'examples': ['Ship về Đà Nẵng bao nhiêu?', 'Phí giao hàng thế nào ạ?'],
        }
        payload.update(overrides)
        return self.client.post(
            '/api_dashboard/intents/create/',
            data=json.dumps(payload), content_type='application/json',
        )

    def test_create_intent_with_examples(self):
        response = self._create_intent()
        self.assertEqual(response.status_code, 200)
        intent = CompanyIntent.objects.get(**self.scope)
        self.assertEqual(intent.key, 'hoi-phi-giao-hang')
        self.assertEqual(intent.examples.count(), 2)

    def test_duplicate_key_is_rejected(self):
        self._create_intent()
        response = self._create_intent()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(CompanyIntent.objects.filter(**self.scope).count(), 1)

    def test_publish_then_edit_shows_pending_diff(self):
        from .intent_studio import pending_changes, scope_for

        scope = scope_for(self.manager)
        self._create_intent()
        self.client.post('/api_dashboard/intents/publish/',
                         data=json.dumps({'note': 'v1'}), content_type='application/json')
        self.assertEqual(pending_changes(scope)['total'], 0)

        intent = CompanyIntent.objects.get(**self.scope)
        self.client.post(
            f'/api_dashboard/intents/{intent.id}/update/',
            data=json.dumps({'name': 'Hỏi phí ship', 'action_type': 'bot_reply'}),
            content_type='application/json',
        )
        diff = pending_changes(scope)
        self.assertEqual(diff['changed'], ['Hỏi phí ship'])

    def test_rollback_restores_published_snapshot(self):
        self._create_intent()
        self.client.post('/api_dashboard/intents/publish/',
                         data=json.dumps({}), content_type='application/json')
        intent = CompanyIntent.objects.get(**self.scope)
        intent.name = 'Tên đã đổi sai'
        intent.save(update_fields=['name'])

        response = self.client.post('/api_dashboard/intents/rollback/',
                                    data=json.dumps({'version': 1}), content_type='application/json')
        self.assertEqual(response.status_code, 200)
        intent.refresh_from_db()
        self.assertEqual(intent.name, 'Hỏi phí giao hàng')

    def test_intent_of_another_account_is_not_reachable(self):
        stranger = User.objects.create_user('intent-stranger', 'is@x.vn', 'pw12345')
        foreign = CompanyIntent.objects.create(owner=stranger, key='cua-nguoi-khac', name='Của người khác')
        response = self.client.post(f'/api_dashboard/intents/{foreign.id}/delete/')
        self.assertEqual(response.status_code, 404)
        self.assertTrue(CompanyIntent.objects.filter(pk=foreign.pk).exists())

    def test_test_text_returns_ranking(self):
        self._create_intent()
        response = self.client.post(
            '/api_dashboard/intents/test/',
            data=json.dumps({'text': 'phí giao hàng thế nào'}), content_type='application/json',
        )
        payload = response.json()
        self.assertTrue(payload['matched'])
        self.assertEqual(payload['intent']['key'], 'hoi-phi-giao-hang')
        self.assertIn('ranking', payload)


class IntentReviewScopingTests(TestCase):
    def setUp(self):
        from .models import FlowiseIntentRecord

        self.client = Client()
        self.company = Company.objects.create(name='Rà soát', code='RASOAT', slug='ra-soat')
        self.other = Company.objects.create(name='Khác', code='KHAC3', slug='khac-review')
        self.manager = User.objects.create_user('review-manager', 'rm@x.vn', 'pw12345')
        UserRole.objects.create(user=self.manager, company=self.company, role='manager', is_active=True)

        self.mine = FlowiseIntentRecord.objects.create(
            company=self.company, session_id='web:mine', intent='hoi_gia',
            user_question='Giá bao nhiêu vậy shop?',
        )
        self.theirs = FlowiseIntentRecord.objects.create(
            company=self.other, session_id='web:theirs', intent='hoi_gia',
            user_question='Bí mật của công ty khác',
        )
        self.client.force_login(self.manager)

    def test_list_hides_other_company_records(self):
        response = self.client.get('/flowise-intents/')
        self.assertEqual(response.status_code, 200)
        ids = {str(item.id) for item in response.context['page_obj'].object_list}
        self.assertEqual(ids, {str(self.mine.id)})
        self.assertEqual(response.context['total_records'], 1)

    def test_detail_of_other_company_is_404(self):
        response = self.client.get(f'/flowise-intents/{self.theirs.id}/')
        self.assertEqual(response.status_code, 404)

    def test_bulk_review_only_touches_own_records(self):
        from .models import FlowiseIntentRecord

        response = self.client.post(
            '/api_dashboard/intent-records/bulk-review/',
            data=json.dumps({
                'ids': [str(self.mine.id), str(self.theirs.id)],
                'review_status': 'approved',
            }),
            content_type='application/json',
        )
        self.assertEqual(response.json()['updated'], 1)
        self.theirs.refresh_from_db()
        self.assertEqual(self.theirs.review_status, FlowiseIntentRecord.REVIEW_STATUS_PENDING)

    def test_promote_adds_customer_question_as_intent_example(self):
        intent = CompanyIntent.objects.create(company=self.company, key='hoi-gia', name='Hỏi giá')
        response = self.client.post(
            '/api_dashboard/intent-records/promote/',
            data=json.dumps({'ids': [str(self.mine.id)], 'intent_id': str(intent.id)}),
            content_type='application/json',
        )
        self.assertEqual(response.json()['added'], 1)
        self.assertTrue(intent.examples.filter(text='Giá bao nhiêu vậy shop?').exists())

    def test_export_csv_only_contains_own_rows(self):
        response = self.client.get('/flowise-intents/export/')
        body = response.content.decode('utf-8')
        self.assertIn('Giá bao nhiêu vậy shop?', body)
        self.assertNotIn('Bí mật của công ty khác', body)


class FlowiseLogScopingTests(TestCase):
    def setUp(self):
        from .models import FlowiseLog

        self.client = Client()
        self.company = Company.objects.create(name='Log Co', code='LOGCO', slug='log-co')
        self.other = Company.objects.create(name='Log Khác', code='LOGKHAC', slug='log-khac')
        self.manager = User.objects.create_user('log-manager', 'lm@x.vn', 'pw12345')
        UserRole.objects.create(user=self.manager, company=self.company, role='manager', is_active=True)

        self.mine = FlowiseLog.objects.create(
            company=self.company, session_id='web:mine', question='Câu của tôi', response_text='ok',
        )
        self.theirs = FlowiseLog.objects.create(
            company=self.other, session_id='web:theirs', question='Câu công ty khác', response_text='ok',
        )
        self.client.force_login(self.manager)

    def test_list_hides_other_company_logs(self):
        response = self.client.get('/flowise-logs/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_logs'], 1)
        ids = {str(log.id) for log in response.context['page_obj'].object_list}
        self.assertEqual(ids, {str(self.mine.id)})

    def test_detail_of_other_company_is_404(self):
        self.assertEqual(self.client.get(f'/flowise-logs/{self.theirs.id}/').status_code, 404)

    def test_api_detail_of_other_company_is_404(self):
        self.assertEqual(
            self.client.get(f'/api_dashboard/flowise-logs/{self.theirs.id}/').status_code, 404
        )

    def test_export_csv_only_contains_own_rows(self):
        body = self.client.get('/flowise-logs/export/').content.decode('utf-8')
        self.assertIn('Câu của tôi', body)
        self.assertNotIn('Câu công ty khác', body)

    def test_saved_log_inherits_company_from_conversation(self):
        from .flowise_log_utils import save_flowise_log

        Conversation.objects.create(
            company=self.company, session_id='web:new-log', channel='web', user_id='new-log',
        )
        log = save_flowise_log('web:new-log', 'Hỏi gì đó', {'text': 'trả lời'})
        self.assertEqual(log.company_id, self.company.id)


@override_settings(SYSTEM_ROOT_EMAIL='root@example.com')
class AdminAccountManagementTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.root = User.objects.create_superuser(
            username='root@example.com',
            email='root@example.com',
            password='root-password-12345',
        )
        self.member = User.objects.create_user(
            username='member@example.com',
            email='member@example.com',
            password='member-password-12345',
        )
        self.company = Company.objects.create(
            name='Workspace quản trị',
            code='ADMIN-ACCOUNT-TEST',
            slug='admin-account-test',
        )
        UserRole.objects.create(
            user=self.member,
            company=self.company,
            role='admin',
            created_by=self.root,
        )

    def test_only_superuser_can_open_account_management(self):
        self.client.force_login(self.member)

        response = self.client.get('/admin-console/accounts/')

        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlparse(response['Location']).path, '/')

    def test_root_sees_central_account_and_workspace_information(self):
        self.client.force_login(self.root)

        response = self.client.get('/admin-console/accounts/?q=member')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'member@example.com')
        self.assertContains(response, 'Workspace quản trị')
        self.assertContains(response, 'root@example.com')

    def test_root_can_grant_system_root_and_action_is_audited(self):
        self.client.force_login(self.root)

        response = self.client.post(
            '/admin-console/accounts/',
            {'user_id': self.member.pk, 'action': 'grant_root'},
        )

        self.assertRedirects(response, '/admin-console/accounts/')
        self.member.refresh_from_db()
        self.assertTrue(self.member.is_active)
        self.assertTrue(self.member.is_staff)
        self.assertTrue(self.member.is_superuser)
        self.assertTrue(
            AuditLog.objects.filter(
                user=self.root,
                target_type='User',
                target_id=str(self.member.pk),
                metadata__account_action='grant_root',
            ).exists()
        )

    def test_protected_root_cannot_be_deactivated_or_demoted(self):
        self.client.force_login(self.root)

        for action in ('deactivate', 'revoke_root'):
            with self.subTest(action=action):
                response = self.client.post(
                    '/admin-console/accounts/',
                    {'user_id': self.root.pk, 'action': action},
                )
                self.assertRedirects(response, '/admin-console/accounts/')

        self.root.refresh_from_db()
        self.assertTrue(self.root.is_active)
        self.assertTrue(self.root.is_staff)
        self.assertTrue(self.root.is_superuser)
