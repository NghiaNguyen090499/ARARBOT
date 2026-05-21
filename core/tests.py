"""
Tests for chatdash core app
"""
import json
import uuid
from datetime import datetime, timezone as dt_timezone
from io import BytesIO, StringIO
from unittest.mock import Mock, patch
from django.contrib.admin.sites import AdminSite
from django.core.management import call_command
from django.test import TestCase, Client, SimpleTestCase, override_settings
from django.utils.html import escapejs
from django.utils import timezone
from django.contrib.auth.models import User
from .models import Conversation, Message, ApiToken, Customer
from .admin_models import Company, UserRole
from .facebook_admin import FacebookPageAdmin
from .facebook_models import FacebookPage
from .sales_models import SalesCustomer, SalesLead
from . import facebook_views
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
        
        # Create test conversation
        self.conv = Conversation.objects.create(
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
    
    def test_dashboard_loads(self):
        """Test dashboard redirects anonymous users to login"""
        response = self.client.get('/')
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response.url)
    
    def test_conversation_detail_loads(self):
        """Test conversation detail page loads for authenticated user"""
        self.client.force_login(self.user)
        response = self.client.get(f'/c/{self.conv.session_id}')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.conv.session_id)
        self.assertContains(response, 'Test message')
    
    def test_dashboard_search(self):
        """Test dashboard search redirects anonymous users to login"""
        response = self.client.get('/?q=facebook')
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response.url)

    def test_statistics_uses_scope_filters_for_cards_and_table(self):
        self.client.force_login(self.user)

        now = timezone.now()
        in_scope_with_phone = Conversation.objects.create(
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

    def test_conversation_detail_injects_active_api_token(self):
        """Authenticated conversation detail should expose a real API token."""
        ApiToken.objects.create(
            name='ui-token',
            token='ui-token-123',
            is_active=True,
        )
        self.client.force_login(self.user)

        response = self.client.get(f'/c/{self.conv.session_id}')

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            f"const BEARER_TOKEN = '{escapejs('ui-token-123')}';",
        )
        self.assertNotContains(response, 'REQUIRED_API_TOKEN_AT_RUNTIME')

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

    def test_company_dashboard_injects_active_api_token(self):
        """Company dashboard should expose the active API token used by UI fetches."""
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

        response = self.client.get(f'/{company.slug}/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            f"const BEARER_TOKEN = '{escapejs('dashboard-token-123')}';",
        )
        self.assertNotContains(response, 'REQUIRED_API_TOKEN_AT_RUNTIME')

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
    @patch('core.facebook_views.sync_broadcast_new_conversation_to_dashboard')
    @patch('core.facebook_views.sync_broadcast_message_to_websocket')
    @patch('core.facebook_views.get_facebook_user_profile', return_value={'name': 'Image Sender'})
    def test_facebook_webhook_saves_image_only_message(
        self,
        mock_profile,
        mock_message_broadcast,
        mock_conversation_broadcast,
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

    @override_settings(READINESS_CHECK_CACHE=False, READINESS_CHECK_REDIS=False, READINESS_CHECK_CELERY=False)
    def test_readyz_minimal(self):
        response = self.client.get("/readyz/")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["checks"]["database"])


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
        mock_get_authorization_url.return_value = ('https://facebook.example/oauth', 'state-123')

        response = self.client.get(
            f'/facebook/oauth/start/?app_id={self.page.app_id}'
            f'&page_id={self.page.page_id}&target_id={self.page.id}'
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], 'https://facebook.example/oauth')

        session = self.client.session
        self.assertEqual(session['facebook_app_id'], self.page.app_id)
        self.assertEqual(session['facebook_app_secret'], self.page.app_secret)
        self.assertEqual(session['facebook_target_page_id'], self.page.page_id)
        self.assertEqual(session['facebook_target_record_id'], str(self.page.id))

    @patch('core.facebook_views.create_or_update_page_from_oauth')
    def test_oauth_callback_uses_target_record_context(self, mock_create_or_update_page):
        self.client.force_login(self.user)
        session = self.client.session
        session['facebook_app_id'] = self.page.app_id
        session['facebook_app_secret'] = self.page.app_secret
        session['facebook_target_page_id'] = 'wrong-page-id'
        session['facebook_target_record_id'] = str(self.page.id)
        session.save()

        mock_create_or_update_page.return_value = (self.page, None)

        response = self.client.get('/facebook/oauth/callback/?code=test-code&state=state-123')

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

