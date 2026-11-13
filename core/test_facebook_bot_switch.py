from unittest.mock import Mock, patch

from django.contrib.auth.models import User
from django.test import Client, SimpleTestCase, TestCase, override_settings

from core import facebook_views
from core.admin_models import Company, UserRole
from core.facebook_models import FacebookPage
from core.facebook_views import (
    _build_facebook_ingest_url,
    _default_facebook_conversation_mode,
    _send_facebook_bot_reply_for_question,
    _sync_facebook_incoming_to_agent,
)
from core.models import Conversation, Customer
from core.tasks import process_facebook_image_batch_task


class FacebookBotSwitchTests(SimpleTestCase):
    def test_ingest_url_is_sibling_of_prediction_endpoint(self):
        self.assertEqual(
            _build_facebook_ingest_url(
                'https://irc-asa.arar.vn/api/v1/prediction/'
            ),
            'https://irc-asa.arar.vn/api/v1/ingest/facebook',
        )

    @override_settings(
        FLOWISE_API_BASE='https://irc-asa.arar.vn/api/v1/prediction',
        FLOWISE_API_TOKEN='sync-token',
        FLOWISE_ALLOWED_HOSTS=['irc-asa.arar.vn'],
        FLOWISE_ALLOW_PRIVATE_HOSTS=False,
        DEBUG=False,
    )
    @patch('core.facebook_views.validate_outbound_url', return_value=(True, ''))
    @patch('core.facebook_views.requests.post')
    def test_ingest_sync_does_not_depend_on_bot_switch(
        self,
        post,
        _validate_url,
    ):
        response = Mock(status_code=200)
        response.json.return_value = {'status': 'stored'}
        post.return_value = response
        page = Mock(company=None)
        page.get_flowise_config.return_value = {}
        conversation = Mock(session_id='facebook:customer-1')
        incoming = Mock(text='Tin của khách', ts=None)

        synced = _sync_facebook_incoming_to_agent(
            page=page,
            conversation=conversation,
            incoming_message=incoming,
            facebook_message_id='mid.customer.1',
            customer_context={
                'customer_exists': False,
                'name': '',
                'phone': '',
            },
        )

        self.assertTrue(synced)
        self.assertEqual(
            post.call_args.kwargs['url'],
            'https://irc-asa.arar.vn/api/v1/ingest/facebook',
        )
        self.assertEqual(
            post.call_args.kwargs['json']['messageId'],
            'mid.customer.1',
        )

    @override_settings(FACEBOOK_BOT_ENABLED=False)
    def test_new_facebook_conversation_defaults_to_human(self):
        self.assertEqual(_default_facebook_conversation_mode(), 'human')

    @override_settings(FACEBOOK_BOT_ENABLED=True)
    def test_enabled_facebook_conversation_defaults_to_bot(self):
        self.assertEqual(_default_facebook_conversation_mode(), 'bot')

    @override_settings(FACEBOOK_BOT_ENABLED=True)
    def test_page_switch_can_disable_only_one_facebook_page(self):
        disabled_page = Mock(metadata={'facebook_bot_enabled': False}, company=None)
        enabled_page = Mock(metadata={'facebook_bot_enabled': True}, company=None)

        self.assertEqual(_default_facebook_conversation_mode(page=disabled_page), 'human')
        self.assertEqual(_default_facebook_conversation_mode(page=enabled_page), 'bot')

    @override_settings(FACEBOOK_BOT_ENABLED=True)
    @patch('core.facebook_views.get_flowise_response')
    def test_page_switch_suppresses_reply_without_disconnecting_page(self, flowise_response):
        page = Mock(
            metadata={'facebook_bot_enabled': False},
            company=None,
            is_active=True,
            page_access_token='still-connected',
        )
        conversation = Mock(session_id='facebook:irc-user', company=None)

        sent = _send_facebook_bot_reply_for_question(
            page=page,
            conversation=conversation,
            psid='irc-user',
            mid='irc-message',
            flowise_question='Xin chào',
            message_ts=None,
        )

        self.assertFalse(sent)
        self.assertTrue(page.is_active)
        self.assertTrue(page.page_access_token)
        flowise_response.assert_not_called()

    @override_settings(FACEBOOK_BOT_ENABLED=False)
    @patch('core.facebook_views.get_flowise_response')
    def test_direct_reply_is_suppressed_before_calling_flowise(self, flowise_response):
        conversation = Mock(session_id='facebook:test-user')

        sent = _send_facebook_bot_reply_for_question(
            page=Mock(),
            conversation=conversation,
            psid='test-user',
            mid='test-message',
            flowise_question='Xin chào',
            message_ts=None,
        )

        self.assertFalse(sent)
        flowise_response.assert_not_called()

    @override_settings(FACEBOOK_BOT_ENABLED=False)
    def test_queued_image_reply_is_suppressed(self):
        result = process_facebook_image_batch_task.run(
            'facebook:test-user',
            'missing-message',
            'test-batch',
        )

        self.assertEqual(result, {'status': 'bot_disabled'})


@override_settings(FACEBOOK_BOT_ENABLED=True)
class FacebookBotScopedManagementTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.company = Company.objects.create(name='IRCVN', code='IRCVN-TEST', slug='ircvn-test')
        self.user = User.objects.create_user(
            'manager@example.com',
            'manager@example.com',
            'pw-test-12345',
        )
        UserRole.objects.create(user=self.user, company=self.company, role='manager')
        self.page = FacebookPage.objects.create(
            user=self.user,
            company=self.company,
            page_id='irc-page',
            page_name='IRC Page',
            app_id='app-id',
            app_secret='app-secret',
            page_access_token='connected-token',
            status='active',
            is_active=True,
        )
        self.conversation = Conversation.objects.create(
            company=self.company,
            session_id='facebook:irc-customer',
            channel='facebook',
            user_id='irc-customer',
            mode='bot',
            metadata={'page_id': self.page.page_id},
        )
        self.client.force_login(self.user)

    def test_disable_bot_keeps_facebook_connection_active(self):
        response = self.client.post(
            f'/facebook/pages/{self.page.page_id}/bot-toggle/',
            {'enabled': 'false'},
        )

        self.assertEqual(response.status_code, 200)
        self.page.refresh_from_db()
        self.conversation.refresh_from_db()
        self.assertFalse(self.page.metadata['facebook_bot_enabled'])
        self.assertTrue(self.page.is_active)
        self.assertEqual(self.page.status, 'active')
        self.assertEqual(self.page.page_access_token, 'connected-token')
        self.assertEqual(self.conversation.mode, 'human')

    def test_page_list_shows_scoped_bot_status(self):
        self.page.metadata = {'facebook_bot_enabled': False}
        self.page.save(update_fields=['metadata'])

        response = self.client.get('/facebook/pages/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Bot trả lời khách')
        self.assertContains(response, 'bot-mode bot-mode--off')
        self.assertContains(response, 'Bot đang tắt')

    def test_customer_context_falls_back_to_facebook_profile_name(self):
        self.conversation.metadata = {
            'page_id': self.page.page_id,
            'user_name': 'Tên Facebook',
        }
        self.conversation.save(update_fields=['metadata'])

        context = facebook_views.get_customer_context(self.conversation)

        self.assertFalse(context['customer_exists'])
        self.assertEqual(context['name'], 'Tên Facebook')

        Customer.objects.create(
            conversation=self.conversation,
            name='',
        )
        context = facebook_views.get_customer_context(self.conversation)

        self.assertTrue(context['customer_exists'])
        self.assertEqual(context['name'], 'Tên Facebook')

    @patch('core.facebook_views._send_facebook_bot_reply_for_question')
    @patch(
        'core.facebook_views.get_flowise_response',
        return_value='Phản hồi chỉ hiển thị trong IRC',
    )
    @patch('core.facebook_views._sync_facebook_incoming_to_agent')
    @patch('core.facebook_views.sync_broadcast_message_to_websocket')
    @patch('core.facebook_views.get_facebook_user_profile', return_value=None)
    def test_disabled_facebook_delivery_still_generates_irc_reply(
        self,
        _profile,
        _broadcast,
        sync_ingest,
        flowise_response,
        send_bot_reply,
    ):
        self.page.metadata = {'facebook_bot_enabled': False}
        self.page.save(update_fields=['metadata'])
        event = {
            'sender': {'id': 'irc-customer'},
            'recipient': {'id': self.page.page_id},
            'timestamp': 1785250800000,
            'message': {
                'mid': 'mid-disabled-bot-sync-1',
                'text': 'Tin vẫn phải xuất hiện bên IRC',
            },
        }

        facebook_views.handle_user_message(None, event)

        incoming = facebook_views.Message.objects.get(
            session_id='facebook:irc-customer',
            direction='in',
        )
        sync_ingest.assert_called_once()
        self.assertEqual(
            sync_ingest.call_args.kwargs['facebook_message_id'],
            'mid-disabled-bot-sync-1',
        )
        self.assertEqual(
            sync_ingest.call_args.kwargs['incoming_message'],
            incoming,
        )
        flowise_response.assert_called_once_with(
            'Tin vẫn phải xuất hiện bên IRC',
            'facebook:irc-customer',
            facebook_views.get_customer_context(self.conversation),
            incoming.ts,
            page=self.page,
            facebook_message_id='mid-disabled-bot-sync-1',
        )
        send_bot_reply.assert_not_called()
