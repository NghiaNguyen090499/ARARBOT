"""
Kiểm thử chế độ duyệt tin.

Điều quan trọng nhất phải khoá lại bằng test: khi bật duyệt tin thì tuyệt đối
không có gì tự đi tới khách. Mọi thứ còn lại (sửa câu, đánh dấu lạc ngữ cảnh,
chống gửi hai lần) chỉ có nghĩa nếu điều đó luôn đúng.
"""
import json
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from core import facebook_views
from core.admin_models import Company, UserRole
from core.draft_utils import approve_draft, create_draft, mark_open_drafts_stale, review_mode_enabled
from core.facebook_models import FacebookPage
from core.models import Conversation, Message, MessageDraft


@override_settings(FACEBOOK_BOT_ENABLED=True, DRAFT_REVIEW_ENABLED=True)
class ReviewModeFlagTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='IRCVN', code='IRC-REVIEW', slug='irc-review')
        self.user = User.objects.create_user('agent@example.com', 'agent@example.com', 'pw-test-12345')
        UserRole.objects.create(user=self.user, company=self.company, role='manager')
        self.page = FacebookPage.objects.create(
            user=self.user,
            company=self.company,
            page_id='review-page',
            page_name='Review Page',
            app_id='app-id',
            app_secret='app-secret',
            page_access_token='connected-token',
            status='active',
            is_active=True,
        )

    def test_review_mode_defaults_to_off(self):
        self.assertFalse(review_mode_enabled(page=self.page))

    def test_page_flag_overrides_company_flag(self):
        self.company.metadata = {'facebook_review_mode': True}
        self.company.save(update_fields=['metadata'])
        self.assertTrue(review_mode_enabled(page=self.page))

        self.page.metadata = {'facebook_review_mode': False}
        self.page.save(update_fields=['metadata'])
        self.assertFalse(review_mode_enabled(page=self.page))

    def test_pages_manage_shows_review_toggle(self):
        client = Client()
        client.force_login(self.user)

        response = client.get('/facebook/pages/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Duyệt tin trước khi gửi')
        self.assertContains(response, 'Bật duyệt tin')

    def test_review_mode_hides_bot_as_active_in_page_list(self):
        """Bật duyệt tin thì ô "Bot tự động" không được báo đang bật."""
        self.page.metadata = {'facebook_review_mode': True, 'facebook_bot_enabled': True}
        self.page.save(update_fields=['metadata'])
        client = Client()
        client.force_login(self.user)

        response = client.get('/facebook/pages/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Tắt duyệt tin')
        self.assertContains(response, 'Bật bot')

    def test_toggle_endpoint_moves_conversations_out_of_bot_mode(self):
        conversation = Conversation.objects.create(
            company=self.company,
            session_id='facebook:review-customer',
            channel='facebook',
            user_id='review-customer',
            mode='bot',
            metadata={'page_id': self.page.page_id},
        )
        client = Client()
        client.force_login(self.user)

        response = client.post(
            f'/facebook/pages/{self.page.page_id}/review-toggle/',
            {'enabled': 'true'},
        )

        self.assertEqual(response.status_code, 200)
        self.page.refresh_from_db()
        conversation.refresh_from_db()
        self.assertTrue(self.page.metadata['facebook_review_mode'])
        self.assertEqual(conversation.mode, 'human')
        # Bật duyệt tin không được đụng vào kết nối Facebook.
        self.assertTrue(self.page.is_active)
        self.assertEqual(self.page.page_access_token, 'connected-token')


@override_settings(FACEBOOK_BOT_ENABLED=True, DRAFT_REVIEW_ENABLED=True)
class ReviewModeWebhookTests(TestCase):
    """Khách nhắn tới Page đã bật duyệt tin thì phải có nháp, không có tin gửi đi."""

    def setUp(self):
        self.company = Company.objects.create(name='IRCVN', code='IRC-HOOK', slug='irc-hook')
        self.user = User.objects.create_user('hook@example.com', 'hook@example.com', 'pw-test-12345')
        UserRole.objects.create(user=self.user, company=self.company, role='manager')
        self.page = FacebookPage.objects.create(
            user=self.user,
            company=self.company,
            page_id='hook-page',
            page_name='Hook Page',
            app_id='app-id',
            app_secret='app-secret',
            page_access_token='connected-token',
            status='active',
            is_active=True,
            metadata={'facebook_review_mode': True},
        )

    def _event(self, mid='mid-review-1', text='Điện thoại này còn hàng không?'):
        return {
            'sender': {'id': 'hook-customer'},
            'recipient': {'id': self.page.page_id},
            'timestamp': 1785250800000,
            'message': {'mid': mid, 'text': text},
        }

    @patch('core.facebook_views.get_flowise_response', return_value='Dạ còn hàng ạ, bên em giao trong ngày.')
    @patch('core.facebook_views._sync_facebook_incoming_to_agent')
    @patch('core.facebook_views.sync_broadcast_message_to_websocket')
    @patch('core.facebook_views.get_facebook_user_profile', return_value=None)
    def test_review_mode_stores_draft_and_sends_nothing(self, _profile, _broadcast, _ingest, _flowise):
        with patch.object(FacebookPage, 'send_text_message') as send:
            facebook_views.handle_user_message(None, self._event())

        send.assert_not_called()
        self.assertFalse(Message.objects.filter(direction='out').exists())

        draft = MessageDraft.objects.get(session_id='facebook:hook-customer')
        self.assertEqual(draft.status, MessageDraft.STATUS_PENDING)
        self.assertEqual(draft.original_text, 'Dạ còn hàng ạ, bên em giao trong ngày.')
        self.assertEqual(draft.source_text, 'Điện thoại này còn hàng không?')
        self.assertEqual(draft.company, self.company)
        self.assertEqual(draft.ai_meta['page_id'], self.page.page_id)

    @patch('core.facebook_views.get_flowise_response', return_value='Câu trả lời AI')
    @patch('core.facebook_views._sync_facebook_incoming_to_agent')
    @patch('core.facebook_views.sync_broadcast_message_to_websocket')
    @patch('core.facebook_views.get_facebook_user_profile', return_value=None)
    def test_review_mode_wins_over_bot_switch(self, _profile, _broadcast, _ingest, _flowise):
        """Bật cả công tắc bot lẫn duyệt tin thì duyệt tin thắng — không tự gửi."""
        self.page.metadata = {'facebook_review_mode': True, 'facebook_bot_enabled': True}
        self.page.save(update_fields=['metadata'])

        with patch.object(FacebookPage, 'send_text_message') as send:
            facebook_views.handle_user_message(None, self._event(mid='mid-review-2'))

        send.assert_not_called()
        self.assertEqual(MessageDraft.objects.filter(status=MessageDraft.STATUS_PENDING).count(), 1)

    @patch('core.facebook_views.get_flowise_response', return_value='Câu trả lời AI')
    @patch('core.facebook_views._sync_facebook_incoming_to_agent')
    @patch('core.facebook_views.sync_broadcast_message_to_websocket')
    @patch('core.facebook_views.get_facebook_user_profile', return_value=None)
    def test_second_customer_message_marks_previous_draft_stale(self, _profile, _broadcast, _ingest, _flowise):
        facebook_views.handle_user_message(None, self._event(mid='mid-a', text='Câu hỏi 1'))
        facebook_views.handle_user_message(None, self._event(mid='mid-b', text='Câu hỏi 2'))

        drafts = MessageDraft.objects.filter(session_id='facebook:hook-customer').order_by('created_at')
        self.assertEqual(drafts.count(), 2)
        self.assertEqual(drafts[0].status, MessageDraft.STATUS_STALE)
        self.assertEqual(drafts[1].status, MessageDraft.STATUS_PENDING)


class DraftApprovalTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='IRCVN', code='IRC-APPROVE', slug='irc-approve')
        self.user = User.objects.create_user('review@example.com', 'review@example.com', 'pw-test-12345')
        UserRole.objects.create(user=self.user, company=self.company, role='manager')
        self.conversation = Conversation.objects.create(
            company=self.company,
            session_id='facebook:approve-customer',
            channel='facebook',
            user_id='approve-customer',
            mode='human',
            metadata={'page_id': 'approve-page'},
        )
        # Cửa sổ 24 giờ tính từ tin cuối của khách, nên phải có tin vào gần đây.
        self.inbound = Message.objects.create(
            session_id=self.conversation.session_id,
            direction='in',
            type='text',
            text='Khách hỏi giá',
            ts=timezone.now(),
        )
        self.draft = create_draft(
            self.conversation,
            'Dạ máy này 12 triệu ạ.',
            source_message=self.inbound,
        )

    @patch('core.messaging.send_message_by_channel', return_value=(True, {'message_id': 'fb-1'}))
    def test_approve_sends_original_text_and_marks_approved(self, send):
        ok, result = approve_draft(self.draft.id, self.user)

        self.assertTrue(ok)
        self.assertEqual(send.call_args[0][2], 'Dạ máy này 12 triệu ạ.')

        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, MessageDraft.STATUS_APPROVED)
        self.assertFalse(self.draft.was_edited)
        self.assertEqual(self.draft.reviewed_by, self.user)

        sent = Message.objects.get(direction='out')
        self.assertEqual(sent.raw['source'], 'draft-approved')
        self.assertEqual(sent.raw['draft_id'], str(self.draft.id))
        self.assertEqual(self.draft.sent_message, sent)

    @patch('core.messaging.send_message_by_channel', return_value=(True, {'message_id': 'fb-2'}))
    def test_edited_approval_keeps_original_for_comparison(self, send):
        ok, _ = approve_draft(self.draft.id, self.user, text='Dạ máy này 11.9 triệu ạ.')

        self.assertTrue(ok)
        self.assertEqual(send.call_args[0][2], 'Dạ máy này 11.9 triệu ạ.')

        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, MessageDraft.STATUS_EDITED)
        self.assertTrue(self.draft.was_edited)
        # Bản AI phải còn nguyên: đó là dữ liệu để đo AI sai ở đâu.
        self.assertEqual(self.draft.original_text, 'Dạ máy này 12 triệu ạ.')
        self.assertEqual(self.draft.edited_text, 'Dạ máy này 11.9 triệu ạ.')

    @patch('core.messaging.send_message_by_channel', return_value=(True, {'message_id': 'fb-3'}))
    def test_second_approval_is_refused(self, send):
        approve_draft(self.draft.id, self.user)
        ok, result = approve_draft(self.draft.id, self.user)

        self.assertFalse(ok)
        self.assertEqual(result['error_code'], 'already_resolved')
        self.assertEqual(send.call_count, 1)
        self.assertEqual(Message.objects.filter(direction='out').count(), 1)

    @patch('core.messaging.send_message_by_channel', return_value=(False, {'error': 'Token hết hạn'}))
    def test_send_failure_marks_draft_failed_without_message(self, _send):
        ok, result = approve_draft(self.draft.id, self.user)

        self.assertFalse(ok)
        self.assertEqual(result['error_code'], 'send_failed')
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, MessageDraft.STATUS_FAILED)
        self.assertIn('Token hết hạn', self.draft.error)
        self.assertFalse(Message.objects.filter(direction='out').exists())

    @patch('core.messaging.send_message_by_channel', return_value=(True, {'message_id': 'fb-4'}))
    def test_approval_blocked_outside_facebook_24h_window(self, send):
        self.inbound.ts = timezone.now() - timezone.timedelta(hours=30)
        self.inbound.save(update_fields=['ts'])

        ok, result = approve_draft(self.draft.id, self.user)

        self.assertFalse(ok)
        self.assertEqual(result['error_code'], 'messaging_window')
        send.assert_not_called()

    @patch('core.messaging.send_message_by_channel', return_value=(True, {'message_id': 'fb-5'}))
    def test_stale_draft_can_still_be_approved(self, send):
        mark_open_drafts_stale(self.conversation.session_id)
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, MessageDraft.STATUS_STALE)

        ok, _ = approve_draft(self.draft.id, self.user)

        self.assertTrue(ok)
        send.assert_called_once()


class DraftApiTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='IRCVN', code='IRC-API', slug='irc-api')
        self.other_company = Company.objects.create(name='Khác', code='OTHER-API', slug='other-api')
        self.user = User.objects.create_user('api@example.com', 'api@example.com', 'pw-test-12345')
        UserRole.objects.create(user=self.user, company=self.company, role='manager')

        self.conversation = Conversation.objects.create(
            company=self.company,
            session_id='facebook:api-customer',
            channel='facebook',
            user_id='api-customer',
            mode='human',
            metadata={'page_id': 'api-page', 'user_name': 'Chị Lan'},
        )
        Message.objects.create(
            session_id=self.conversation.session_id,
            direction='in',
            type='text',
            text='Cho em hỏi giá',
            ts=timezone.now(),
        )
        self.draft = create_draft(self.conversation, 'Dạ 12 triệu ạ.')

        self.foreign_conversation = Conversation.objects.create(
            company=self.other_company,
            session_id='facebook:foreign-customer',
            channel='facebook',
            user_id='foreign-customer',
            mode='human',
        )
        self.foreign_draft = create_draft(self.foreign_conversation, 'Nháp của công ty khác')

        self.client = Client()
        self.client.force_login(self.user)

    def test_list_only_returns_own_company_drafts(self):
        response = self.client.get('/api_dashboard/drafts/')

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        ids = [d['id'] for d in payload['drafts']]
        self.assertIn(str(self.draft.id), ids)
        self.assertNotIn(str(self.foreign_draft.id), ids)
        self.assertEqual(payload['drafts'][0]['customer_name'], 'Chị Lan')

    def test_cannot_approve_another_company_draft(self):
        with patch('core.messaging.send_message_by_channel') as send:
            response = self.client.post(
                f'/api_dashboard/drafts/{self.foreign_draft.id}/approve/',
                data=json.dumps({}),
                content_type='application/json',
            )

        self.assertEqual(response.status_code, 404)
        send.assert_not_called()
        self.foreign_draft.refresh_from_db()
        self.assertEqual(self.foreign_draft.status, MessageDraft.STATUS_PENDING)

    @patch('core.messaging.send_message_by_channel', return_value=(True, {'message_id': 'fb-api'}))
    def test_approve_endpoint_sends_and_returns_draft(self, send):
        response = self.client.post(
            f'/api_dashboard/drafts/{self.draft.id}/approve/',
            data=json.dumps({'text': 'Dạ 12 triệu ạ.'}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload['ok'])
        self.assertEqual(payload['draft']['status'], MessageDraft.STATUS_APPROVED)
        send.assert_called_once()

    def test_reject_endpoint_marks_rejected(self):
        response = self.client.post(
            f'/api_dashboard/drafts/{self.draft.id}/reject/',
            data=json.dumps({'note': 'Không dùng được'}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, MessageDraft.STATUS_REJECTED)
        self.assertEqual(self.draft.stale_reason, 'Không dùng được')

    def test_stats_reports_straight_through_rate(self):
        MessageDraft.objects.filter(id=self.draft.id).update(status=MessageDraft.STATUS_APPROVED)
        create_draft(self.conversation, 'Câu bị sửa')
        MessageDraft.objects.filter(
            session_id=self.conversation.session_id,
            status=MessageDraft.STATUS_PENDING,
        ).update(status=MessageDraft.STATUS_EDITED)

        response = self.client.get('/api_dashboard/drafts/stats/')

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['reviewed'], 2)
        self.assertEqual(payload['straight_through_rate'], 50.0)

    def test_review_page_renders(self):
        response = self.client.get('/duyet-tin/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Duyệt tin')
        self.assertContains(response, 'Duyệt thẳng không sửa')


class DraftExpiryTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='IRCVN', code='IRC-EXP', slug='irc-exp')
        self.conversation = Conversation.objects.create(
            company=self.company,
            session_id='facebook:expiry-customer',
            channel='facebook',
            user_id='expiry-customer',
            mode='human',
        )

    @override_settings(DRAFT_REVIEW_EXPIRY_MINUTES=30)
    def test_overdue_drafts_are_expired(self):
        from core.draft_utils import expire_overdue_drafts

        draft = create_draft(self.conversation, 'Câu để lâu')
        MessageDraft.objects.filter(id=draft.id).update(
            created_at=timezone.now() - timezone.timedelta(minutes=45)
        )

        expire_overdue_drafts()

        draft.refresh_from_db()
        self.assertEqual(draft.status, MessageDraft.STATUS_EXPIRED)

    @override_settings(DRAFT_REVIEW_EXPIRY_MINUTES=30)
    def test_fresh_drafts_are_left_alone(self):
        from core.draft_utils import expire_overdue_drafts

        draft = create_draft(self.conversation, 'Câu mới')
        expire_overdue_drafts()

        draft.refresh_from_db()
        self.assertEqual(draft.status, MessageDraft.STATUS_PENDING)
