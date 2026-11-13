"""
Lịch giờ là hẹn giờ gạt công tắc bot (tính năng duyệt tin tắt, từ 13/11/2026).

Sự cố 10–12/11/2026: admin đặt lịch Ca đêm trong lúc công tắc đang tắt; lịch cũ
chỉ ép duyệt tin ban ngày chứ không bật công tắc, nên ban đêm bot im hẳn. Yêu
cầu mới của chủ Page: công tắc bật là bot chạy, bất kể giờ; lịch chỉ tự bật lúc
vào ca và tự tắt lúc hết ca.
"""
import json
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings

from core import facebook_views
from core.admin_models import AuditLog, Company, UserRole
from core.bot_schedule import APPLIED_KEY, is_within_schedule, night_shift_schedule, resolve_bot_schedule
from core.draft_utils import review_mode_enabled
from core.facebook_models import FacebookPage
from core.facebook_views import apply_bot_schedule_to_switch, page_bot_mode_summary
from core.models import Conversation, Message, MessageDraft

SAIGON = ZoneInfo('Asia/Ho_Chi_Minh')
DAYS = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')
NEVER_OPEN = {'enabled': True, 'timezone': 'Asia/Ho_Chi_Minh', 'windows': {d: [['23:58', '23:59']] for d in DAYS}}


def at(day, hour, minute=0):
    # 13/11/2026 là thứ Sáu.
    return datetime(2026, 11, day, hour, minute, tzinfo=SAIGON)


@override_settings(FACEBOOK_BOT_ENABLED=True, DRAFT_REVIEW_ENABLED=False)
class ScheduleTimerTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='IRCVN', code='IRC-TIMER', slug='irc-timer')
        self.user = User.objects.create_user('timer@example.com', 'timer@example.com', 'pw-test-12345')
        UserRole.objects.create(user=self.user, company=self.company, role='manager')
        self.page = FacebookPage.objects.create(
            user=self.user,
            company=self.company,
            page_id='timer-page',
            page_name='Timer Page',
            app_id='app-id',
            app_secret='app-secret',
            page_access_token='connected-token',
            status='active',
            is_active=True,
            metadata={'facebook_bot_enabled': False, 'bot_schedule': night_shift_schedule()},
        )

    def _switch(self):
        self.page.refresh_from_db()
        return self.page.metadata.get('facebook_bot_enabled')

    def _set(self, **values):
        self.page.metadata = {**self.page.metadata, **values}
        self.page.save(update_fields=['metadata'])

    def test_first_sight_of_a_schedule_records_without_flipping(self):
        """Lịch có từ trước bản này: không tắt ngang con bot người trực vừa bật."""
        self._set(facebook_bot_enabled=True)

        self.assertFalse(apply_bot_schedule_to_switch(self.page, now=at(13, 10)))

        self.assertTrue(self._switch())
        self.assertEqual(self.page.metadata[APPLIED_KEY]['within'], False)

    def test_night_shift_turns_bot_on_at_22_and_off_at_08(self):
        apply_bot_schedule_to_switch(self.page, now=at(13, 10))
        self.assertFalse(self._switch())

        self.assertTrue(apply_bot_schedule_to_switch(self.page, now=at(13, 22, 1)))
        self.assertTrue(self._switch())
        self.assertTrue(AuditLog.objects.filter(metadata__source='schedule', metadata__bot_enabled=True).exists())

        # Cùng ca: không gạt lại.
        self.assertFalse(apply_bot_schedule_to_switch(self.page, now=at(14, 3)))

        self.assertTrue(apply_bot_schedule_to_switch(self.page, now=at(14, 8, 1)))
        self.assertFalse(self._switch())

    def test_manual_on_during_the_day_holds_until_08_next_morning(self):
        apply_bot_schedule_to_switch(self.page, now=at(13, 10))
        self._set(facebook_bot_enabled=True)  # người trực bấm Bật ngay lúc 14:00

        self.assertFalse(apply_bot_schedule_to_switch(self.page, now=at(13, 14, 5)))
        self.assertTrue(self._switch())
        apply_bot_schedule_to_switch(self.page, now=at(13, 22, 1))
        self.assertTrue(self._switch())
        apply_bot_schedule_to_switch(self.page, now=at(14, 8, 1))
        self.assertFalse(self._switch())

    def test_manual_off_during_the_shift_holds_until_22_next_evening(self):
        apply_bot_schedule_to_switch(self.page, now=at(13, 10))
        apply_bot_schedule_to_switch(self.page, now=at(13, 22, 1))
        self.assertTrue(self._switch())
        self._set(facebook_bot_enabled=False)

        apply_bot_schedule_to_switch(self.page, now=at(13, 23))
        self.assertFalse(self._switch())
        apply_bot_schedule_to_switch(self.page, now=at(14, 8, 1))
        self.assertFalse(self._switch())
        apply_bot_schedule_to_switch(self.page, now=at(14, 22, 1))
        self.assertTrue(self._switch())

    def test_force_applies_current_state(self):
        self._set(facebook_bot_enabled=True)

        apply_bot_schedule_to_switch(self.page, now=at(13, 10), force=True)

        self.assertFalse(self._switch())

    @override_settings(DRAFT_REVIEW_ENABLED=True)
    def test_review_world_leaves_the_switch_alone(self):
        self.assertFalse(apply_bot_schedule_to_switch(self.page, now=at(13, 22, 1), force=True))
        self.assertFalse(self._switch())

    def test_card_shows_next_automatic_change(self):
        apply_bot_schedule_to_switch(self.page, now=at(13, 10))
        summary = page_bot_mode_summary(self.page, now=at(13, 10))
        self.assertEqual(summary['mode'], 'night')
        self.assertFalse(summary['switch'])
        self.assertIn('Bot tự bật lúc 22:00 hôm nay', summary['detail'])

        self._set(facebook_bot_enabled=True)
        summary = page_bot_mode_summary(self.page, now=at(13, 14))
        self.assertEqual(summary['mode'], 'night')
        self.assertIn('Đang bật tay ngoài ca', summary['detail'])
        self.assertIn('Tự tắt lúc 08:00 ngày mai', summary['detail'])

    def test_choosing_night_mode_in_the_day_applies_now(self):
        self._set(facebook_bot_enabled=True, bot_schedule=None)
        client = Client()
        client.force_login(self.user)

        response = client.post(
            f'/facebook/pages/{self.page.page_id}/bot-mode/',
            data=json.dumps({'mode': 'night'}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.page.refresh_from_db()
        expected = is_within_schedule(resolve_bot_schedule(page=self.page))
        self.assertEqual(self.page.metadata['facebook_bot_enabled'], expected)
        self.assertEqual(self.page.metadata[APPLIED_KEY]['within'], expected)

    def test_off_mode_pauses_the_schedule(self):
        client = Client()
        client.force_login(self.user)

        response = client.post(
            f'/facebook/pages/{self.page.page_id}/bot-mode/',
            data=json.dumps({'mode': 'off'}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.page.refresh_from_db()
        self.assertFalse(self.page.metadata['bot_schedule']['enabled'])
        # 22:00 không được tự bật lại.
        apply_bot_schedule_to_switch(self.page, now=at(13, 22, 1))
        self.assertFalse(self._switch())
        self.assertEqual(page_bot_mode_summary(self.page)['mode'], 'off')

    def test_leftover_review_flags_have_no_effect(self):
        self._set(facebook_review_mode=True)
        self.company.metadata = {'facebook_review_mode': True}
        self.company.save(update_fields=['metadata'])

        self.assertFalse(review_mode_enabled(page=self.page, now=at(13, 10)))

    def test_review_toggle_cannot_turn_review_on(self):
        client = Client()
        client.force_login(self.user)

        response = client.post(f'/facebook/pages/{self.page.page_id}/review-toggle/', {'enabled': 'true'})

        self.assertEqual(response.status_code, 400)

    def test_pages_manage_hides_review_controls_and_offers_switch_now(self):
        client = Client()
        client.force_login(self.user)

        response = client.get('/facebook/pages/')

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Duyệt tin trước khi gửi')
        self.assertNotContains(response, 'id="review-toggle-')
        self.assertNotContains(response, 'Duyệt tin AI')
        self.assertContains(response, 'setBotSwitchNow(')


@override_settings(FACEBOOK_BOT_ENABLED=True, DRAFT_REVIEW_ENABLED=False)
class SwitchDecidesWebhookTests(TestCase):
    """Công tắc bật là bot trả lời, bất kể đang trong hay ngoài ca."""

    def setUp(self):
        self.company = Company.objects.create(name='IRCVN', code='IRC-HOOK2', slug='irc-hook2')
        self.user = User.objects.create_user('hook2@example.com', 'hook2@example.com', 'pw-test-12345')
        self.page = FacebookPage.objects.create(
            user=self.user,
            company=self.company,
            page_id='hook2-page',
            page_name='Hook2 Page',
            app_id='app-id',
            app_secret='app-secret',
            page_access_token='connected-token',
            status='active',
            is_active=True,
            metadata={
                'bot_schedule': NEVER_OPEN,
                # Lịch đã áp "ngoài ca" từ trước: webhook không được gạt lại.
                APPLIED_KEY: {'within': False, 'at': '2026-11-13T00:00:00+00:00'},
            },
        )

    def _event(self, mid):
        return {
            'sender': {'id': 'hook2-customer'},
            'recipient': {'id': self.page.page_id},
            'timestamp': 1785250800000,
            'message': {'mid': mid, 'text': 'Giá thăm khám bao nhiêu?'},
        }

    def _run(self, mid):
        with patch('core.facebook_views.get_flowise_response', return_value='Câu trả lời AI'), \
                patch('core.facebook_views._sync_facebook_incoming_to_agent'), \
                patch('core.facebook_views.sync_broadcast_message_to_websocket'), \
                patch('core.facebook_views.get_facebook_user_profile', return_value=None), \
                patch.object(
                    FacebookPage, 'send_text_message',
                    return_value={'message_id': f'm.out-{mid}', 'recipient_id': 'hook2-customer'},
                ) as send:
            facebook_views.handle_user_message(None, self._event(mid))
        return send

    def test_switch_on_outside_hours_bot_answers(self):
        self.page.metadata = {**self.page.metadata, 'facebook_bot_enabled': True}
        self.page.save(update_fields=['metadata'])

        send = self._run('mid-on')

        send.assert_called()
        conversation = Conversation.objects.get(session_id='facebook:hook2-customer')
        self.assertEqual(conversation.mode, 'bot')
        self.assertFalse(MessageDraft.objects.exists())

    def test_switch_off_bot_stays_silent_and_writes_no_draft(self):
        self.page.metadata = {**self.page.metadata, 'facebook_bot_enabled': False}
        self.page.save(update_fields=['metadata'])

        send = self._run('mid-off')

        send.assert_not_called()
        self.assertFalse(Message.objects.filter(direction='out').exists())
        self.assertFalse(MessageDraft.objects.exists())
        conversation = Conversation.objects.get(session_id='facebook:hook2-customer')
        self.assertEqual(conversation.mode, 'human')
