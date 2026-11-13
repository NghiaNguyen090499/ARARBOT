"""
Lịch chạy bot nhìn từ webhook và từ màn hình quản lý Page.

Hai điều dễ vỡ nhất khi thêm lịch: hội thoại bị khoá ở chế độ người trực sau
một đêm ngoài giờ, và nút bấm trên giao diện nhảy theo giờ thay vì theo công
tắc người dùng đã gạt. Cả hai đều được chốt ở đây.
"""
import json
from datetime import datetime
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.test import Client, SimpleTestCase, TestCase, override_settings

from core.admin_models import Company, UserRole
from core.bot_schedule import (
    is_night_shift,
    night_shift_schedule,
    normalize_schedule,
    resolve_bot_schedule,
)
from core.facebook_models import FacebookPage
from core.facebook_views import _sync_conversation_mode_to_bot_switch, page_bot_mode_summary
from core.models import Conversation

SAIGON = ZoneInfo('Asia/Ho_Chi_Minh')

OFFICE_HOURS = {
    'enabled': True,
    'timezone': 'Asia/Ho_Chi_Minh',
    'windows': {
        'mon': [['08:00', '17:30']],
        'tue': [['08:00', '17:30']],
        'wed': [['08:00', '17:30']],
        'thu': [['08:00', '17:30']],
        'fri': [['08:00', '17:30']],
        'sat': [],
        'sun': [],
    },
}


def conversation_stub(mode='bot', assignee=None, metadata=None):
    return Mock(
        session_id='facebook:khach-1',
        mode=mode,
        assignee=assignee,
        metadata=metadata if metadata is not None else {},
        company=None,
    )


class ConversationModeFollowsSwitchTests(SimpleTestCase):
    def test_disabled_switch_moves_bot_conversation_to_human(self):
        conversation = conversation_stub(mode='bot')

        changed = _sync_conversation_mode_to_bot_switch(conversation, False)

        self.assertTrue(changed)
        self.assertEqual(conversation.mode, 'human')
        self.assertTrue(conversation.metadata['bot_auto_paused'])

    def test_conversation_returns_to_bot_when_the_window_reopens(self):
        # Đây là lỗi chí mạng nếu bỏ sót: tối qua ngoài giờ đẩy hội thoại sang
        # human, sáng nay phải tự về bot chứ không nằm chờ người bấm mãi.
        conversation = conversation_stub(mode='bot')
        _sync_conversation_mode_to_bot_switch(conversation, False)
        self.assertEqual(conversation.mode, 'human')

        changed = _sync_conversation_mode_to_bot_switch(conversation, True)

        self.assertTrue(changed)
        self.assertEqual(conversation.mode, 'bot')
        self.assertFalse(conversation.metadata['bot_auto_paused'])

    def test_human_takeover_survives_the_window_reopening(self):
        conversation = conversation_stub(mode='bot')
        _sync_conversation_mode_to_bot_switch(conversation, False)
        # Người trực nhận hội thoại trong lúc ngoài giờ.
        conversation.assignee = 'agent'

        changed = _sync_conversation_mode_to_bot_switch(conversation, True)

        self.assertFalse(changed)
        self.assertEqual(conversation.mode, 'human')

    def test_conversation_never_auto_paused_is_left_alone(self):
        # Hội thoại do người chuyển sang human từ đầu không mang cờ, nên không
        # được tự kéo về bot.
        conversation = conversation_stub(mode='human', assignee=None, metadata={})

        changed = _sync_conversation_mode_to_bot_switch(conversation, True)

        self.assertFalse(changed)
        self.assertEqual(conversation.mode, 'human')

    def test_flowise_assigned_conversation_still_restores(self):
        conversation = conversation_stub(mode='human', assignee='flowise')

        changed = _sync_conversation_mode_to_bot_switch(conversation, True)

        self.assertTrue(changed)
        self.assertEqual(conversation.mode, 'bot')
        self.assertIsNone(conversation.assignee)

    def test_pause_reason_records_the_schedule(self):
        page = Mock(company=None, metadata={'bot_schedule': normalize_schedule(OFFICE_HOURS)})
        conversation = conversation_stub(mode='bot')

        with patch(
            'core.facebook_views.schedule_forces_review',
            return_value=True,
        ):
            _sync_conversation_mode_to_bot_switch(conversation, False, page=page)

        self.assertEqual(conversation.metadata['bot_auto_paused_reason'], 'schedule')

    def test_pause_reason_records_a_manual_switch(self):
        conversation = conversation_stub(mode='bot')

        _sync_conversation_mode_to_bot_switch(conversation, False, page=Mock(company=None, metadata={}))

        self.assertEqual(conversation.metadata['bot_auto_paused_reason'], 'switch')


@override_settings(FACEBOOK_BOT_ENABLED=True, DRAFT_REVIEW_MODE_DEFAULT=False)
class ScheduleEndpointTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='ARAR', code='arar', slug='arar')
        self.user = User.objects.create_user(
            username='chu-shop',
            email='chu-shop@example.com',
            password='mat-khau-rat-dai-123',
        )
        UserRole.objects.create(user=self.user, company=self.company, role='admin')
        self.page = FacebookPage.objects.create(
            page_id='page-1',
            page_name='Shop ARAR',
            page_access_token='token',
            company=self.company,
            is_active=True,
            metadata={},
        )
        self.client = Client()
        self.client.force_login(self.user)

    def post_schedule(self, url, payload):
        return self.client.post(url, data=json.dumps(payload), content_type='application/json')

    def test_saving_a_page_schedule(self):
        response = self.post_schedule(
            f'/facebook/pages/{self.page.page_id}/schedule/',
            {'enabled': True, 'windows': {'mon': [['08:00', '17:30']]}},
        )

        self.assertEqual(response.status_code, 200)
        self.page.refresh_from_db()
        saved = self.page.metadata['bot_schedule']
        self.assertTrue(saved['enabled'])
        self.assertEqual(saved['windows']['mon'], [['08:00', '17:30']])
        self.assertEqual(saved['updated_by'], self.user.pk)

    def test_saving_a_schedule_leaves_the_connection_untouched(self):
        self.post_schedule(
            f'/facebook/pages/{self.page.page_id}/schedule/',
            {'enabled': True, 'windows': {'mon': [['08:00', '17:30']]}},
        )

        self.page.refresh_from_db()
        self.assertTrue(self.page.is_active)
        self.assertEqual(self.page.page_access_token, 'token')

    def test_disabling_removes_the_schedule_so_workspace_default_applies(self):
        self.page.metadata = {'bot_schedule': normalize_schedule(OFFICE_HOURS)}
        self.page.save(update_fields=['metadata'])

        response = self.post_schedule(
            f'/facebook/pages/{self.page.page_id}/schedule/',
            {'enabled': False, 'windows': {}},
        )

        self.assertEqual(response.status_code, 200)
        self.page.refresh_from_db()
        self.assertNotIn('bot_schedule', self.page.metadata)

    def test_enabled_schedule_without_any_window_is_rejected(self):
        response = self.post_schedule(
            f'/facebook/pages/{self.page.page_id}/schedule/',
            {'enabled': True, 'windows': {'mon': []}},
        )

        self.assertEqual(response.status_code, 400)
        self.page.refresh_from_db()
        self.assertNotIn('bot_schedule', self.page.metadata)

    def test_malformed_body_is_rejected(self):
        response = self.client.post(
            f'/facebook/pages/{self.page.page_id}/schedule/',
            data='không phải json',
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 400)

    def test_saving_a_workspace_default_schedule(self):
        response = self.post_schedule(
            '/facebook/pages/schedule/',
            {'enabled': True, 'windows': {'sat': [['09:00', '12:00']]}},
        )

        self.assertEqual(response.status_code, 200)
        self.company.refresh_from_db()
        self.assertEqual(
            self.company.metadata['bot_schedule']['windows']['sat'],
            [['09:00', '12:00']],
        )

    def test_outsider_cannot_change_another_workspace_schedule(self):
        other = User.objects.create_user(
            username='nguoi-la',
            email='nguoi-la@example.com',
            password='mat-khau-rat-dai-456',
        )
        other_company = Company.objects.create(name='Khác', code='khac', slug='khac')
        UserRole.objects.create(user=other, company=other_company, role='admin')
        client = Client()
        client.force_login(other)

        response = client.post(
            f'/facebook/pages/{self.page.page_id}/schedule/',
            data=json.dumps({'enabled': True, 'windows': {'mon': [['08:00', '17:30']]}}),
            content_type='application/json',
        )

        self.assertIn(response.status_code, (403, 404))
        self.page.refresh_from_db()
        self.assertNotIn('bot_schedule', self.page.metadata)

    def test_anonymous_request_is_not_allowed(self):
        response = Client().post(
            f'/facebook/pages/{self.page.page_id}/schedule/',
            data=json.dumps({'enabled': True, 'windows': {'mon': [['08:00', '17:30']]}}),
            content_type='application/json',
        )
        self.assertIn(response.status_code, (302, 401, 403))


@override_settings(FACEBOOK_BOT_ENABLED=True, DRAFT_REVIEW_ENABLED=True, DRAFT_REVIEW_MODE_DEFAULT=False)
class SwitchResyncsConversationsTests(TestCase):
    """
    Bật bot lại phải kéo hội thoại cũ về chế độ bot.

    Trước đây chỉ có chiều tắt: tắt bot thì đẩy hội thoại sang ``human``, còn bật
    lại thì không làm gì — nên hàng nghìn hội thoại kẹt ở ``human`` và khách vẫn
    không được trả lời dù nút đã hiện "Đang bật".
    """

    def setUp(self):
        self.company = Company.objects.create(name='IRC', code='irc', slug='irc')
        self.user = User.objects.create_user(
            username='quan-tri',
            email='quan-tri@example.com',
            password='mat-khau-rat-dai-789',
        )
        UserRole.objects.create(user=self.user, company=self.company, role='admin')
        self.page = FacebookPage.objects.create(
            page_id='page-irc',
            page_name='IRC',
            page_access_token='token',
            company=self.company,
            is_active=True,
            metadata={'facebook_bot_enabled': False},
        )
        self.client = Client()
        self.client.force_login(self.user)

    def make_conversation(self, session_id, mode='human', assignee=None):
        return Conversation.objects.create(
            company=self.company,
            session_id=session_id,
            channel='facebook',
            user_id=session_id,
            mode=mode,
            assignee=assignee,
            metadata={'page_id': self.page.page_id},
        )

    def test_turning_the_bot_on_pulls_unassigned_conversations_back(self):
        stuck = self.make_conversation('facebook:khach-cu')

        response = self.client.post(
            f'/facebook/pages/{self.page.page_id}/bot-toggle/',
            {'enabled': 'true'},
        )

        self.assertEqual(response.status_code, 200)
        stuck.refresh_from_db()
        self.assertEqual(stuck.mode, 'bot')

    def test_conversations_an_agent_holds_are_left_alone(self):
        held = self.make_conversation('facebook:dang-cham-soc', assignee='agent')

        self.client.post(
            f'/facebook/pages/{self.page.page_id}/bot-toggle/',
            {'enabled': 'true'},
        )

        held.refresh_from_db()
        self.assertEqual(held.mode, 'human')
        self.assertEqual(held.assignee, 'agent')

    def test_turning_the_bot_on_while_review_is_on_keeps_conversations_human(self):
        # Duyệt tin vẫn chặn đường gửi thẳng, nên đừng báo "bot đang trả lời".
        self.page.metadata = {'facebook_bot_enabled': False, 'facebook_review_mode': True}
        self.page.save(update_fields=['metadata'])
        stuck = self.make_conversation('facebook:khach-cu')

        self.client.post(
            f'/facebook/pages/{self.page.page_id}/bot-toggle/',
            {'enabled': 'true'},
        )

        stuck.refresh_from_db()
        self.assertEqual(stuck.mode, 'human')

    def test_turning_review_off_returns_conversations_to_the_bot(self):
        self.page.metadata = {'facebook_bot_enabled': True, 'facebook_review_mode': True}
        self.page.save(update_fields=['metadata'])
        stuck = self.make_conversation('facebook:khach-cu')

        self.client.post(
            f'/facebook/pages/{self.page.page_id}/review-toggle/',
            {'enabled': 'false'},
        )

        stuck.refresh_from_db()
        self.assertEqual(stuck.mode, 'bot')

    def test_turning_the_bot_off_still_moves_conversations_to_human(self):
        self.page.metadata = {'facebook_bot_enabled': True}
        self.page.save(update_fields=['metadata'])
        running = self.make_conversation('facebook:dang-chay', mode='bot')

        self.client.post(
            f'/facebook/pages/{self.page.page_id}/bot-toggle/',
            {'enabled': 'false'},
        )

        running.refresh_from_db()
        self.assertEqual(running.mode, 'human')


class ExtraWindowEndpointTests(TestCase):
    """Lưu khung giờ phát sinh qua đúng endpoint của hộp thoại Đặt giờ bot."""

    setUp = ScheduleEndpointTests.setUp
    post_schedule = ScheduleEndpointTests.post_schedule

    def _day(self):
        from datetime import timedelta
        from django.utils import timezone as dj_tz
        return (dj_tz.localdate() + timedelta(days=3)).isoformat()

    def test_saving_weekly_plus_extra(self):
        response = self.post_schedule(f'/facebook/pages/{self.page.page_id}/schedule/', {
            'enabled': True, 'windows': {'mon': [['22:00', '08:00']]},
            'extra': [{'date': self._day(), 'start': '14:30', 'end': '22:00', 'note': 'Người trực bận'}],
        })
        self.assertEqual(response.status_code, 200)
        self.page.refresh_from_db()
        self.assertEqual(self.page.metadata['bot_schedule']['extra'][0]['note'], 'Người trực bận')
        self.assertEqual(response.json()['schedule']['extra_upcoming'], 1)

    def test_extra_only_schedule_is_accepted(self):
        response = self.post_schedule(f'/facebook/pages/{self.page.page_id}/schedule/', {
            'enabled': True, 'windows': {}, 'extra': [{'date': self._day(), 'start': '09:00', 'end': '11:00'}],
        })
        self.assertEqual(response.status_code, 200)

    def test_incomplete_extra_is_reported_not_swallowed(self):
        response = self.post_schedule(f'/facebook/pages/{self.page.page_id}/schedule/', {
            'enabled': True, 'windows': {'mon': [['22:00', '08:00']]},
            'extra': [{'date': self._day(), 'start': '14:30', 'end': ''}],
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn('phát sinh', response.json()['error'])
        self.page.refresh_from_db()
        self.assertNotIn('bot_schedule', self.page.metadata)

    def test_page_list_shows_the_extra_badge_and_ships_extras_to_the_modal(self):
        self.post_schedule(f'/facebook/pages/{self.page.page_id}/schedule/', {
            'enabled': True, 'windows': {'mon': [['22:00', '08:00']]},
            'extra': [{'date': self._day(), 'start': '14:30', 'end': '22:00'}],
        })
        response = self.client.get('/facebook/pages/')
        self.assertContains(response, '+1 phát sinh')
        self.assertContains(response, 'Khung giờ phát sinh')
        self.assertContains(response, '"extra"')


class BotModeCardTests(TestCase):
    """
    Thẻ Page gộp công tắc + lịch + duyệt tin thành một ô chọn chế độ.

    Sự cố 09/11/2026: công tắc bật, lịch chỉ còn một khung phát sinh đã hết hạn,
    bot im suốt đêm mà thẻ vẫn ghi "Bật". Câu trạng thái phải nói thẳng điều đó.
    """

    setUp = ScheduleEndpointTests.setUp

    def _summary_at(self, moment, metadata):
        self.page.metadata = metadata
        self.page.save(update_fields=['metadata'])
        return page_bot_mode_summary(self.page, now=moment)

    def _page_list_at(self, moment, metadata):
        self.page.metadata = metadata
        self.page.save(update_fields=['metadata'])
        with patch('django.utils.timezone.now', return_value=moment):
            return self.client.get('/facebook/pages/')

    @override_settings(DRAFT_REVIEW_ENABLED=True)
    def test_expired_extra_only_schedule_is_flagged_as_never_running(self):
        summary = self._summary_at(
            datetime(2026, 11, 9, 23, 0, tzinfo=SAIGON),
            {
                'facebook_bot_enabled': True,
                'bot_schedule': {
                    'enabled': True,
                    'timezone': 'Asia/Ho_Chi_Minh',
                    'windows': {day: [] for day in ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')},
                    'extra': [{'date': '2026-11-01', 'start': '15:16', 'end': '09:00'}],
                },
            },
        )

        self.assertEqual(summary['tone'], 'alert')
        self.assertEqual(summary['headline'], 'Bot sẽ không tự trả lời nữa')

    def test_night_shift_at_night_answers_and_says_when_it_stops(self):
        summary = self._summary_at(
            datetime(2026, 11, 9, 23, 0, tzinfo=SAIGON),
            {'facebook_bot_enabled': True, 'bot_schedule': night_shift_schedule()},
        )

        self.assertEqual(summary['mode'], 'night')
        self.assertEqual(summary['tone'], 'on')
        self.assertIn('08:00 ngày mai', summary['detail'])

    @override_settings(DRAFT_REVIEW_ENABLED=True)
    def test_night_shift_by_day_says_when_the_bot_comes_back(self):
        summary = self._summary_at(
            datetime(2026, 11, 10, 12, 0, tzinfo=SAIGON),
            {'facebook_bot_enabled': True, 'bot_schedule': night_shift_schedule()},
        )

        self.assertEqual(summary['mode'], 'night')
        self.assertEqual(summary['tone'], 'wait')
        self.assertIn('22:00 hôm nay', summary['detail'])
        # Thanh 24 giờ: 00:00–08:00 và 22:00–24:00.
        self.assertEqual(
            summary['timeline']['segments'],
            [{'left': 0.0, 'width': 33.33}, {'left': 91.67, 'width': 8.33}],
        )

    @override_settings(DRAFT_REVIEW_ENABLED=True)
    def test_switch_off_wins_over_any_schedule(self):
        summary = self._summary_at(
            datetime(2026, 11, 9, 23, 0, tzinfo=SAIGON),
            {'facebook_bot_enabled': False, 'bot_schedule': night_shift_schedule()},
        )

        self.assertEqual(summary['mode'], 'off')
        self.assertEqual(summary['tone'], 'off')
        self.assertIsNone(summary['timeline'])

    @override_settings(DRAFT_REVIEW_ENABLED=True)
    def test_review_mode_is_called_out_even_when_always_on(self):
        summary = self._summary_at(
            datetime(2026, 11, 9, 23, 0, tzinfo=SAIGON),
            {'facebook_bot_enabled': True, 'facebook_review_mode': True},
        )

        self.assertEqual(summary['mode'], 'always')
        self.assertEqual(summary['tone'], 'wait')

    def test_office_hours_count_as_custom(self):
        summary = self._summary_at(
            datetime(2026, 10, 26, 9, 0, tzinfo=SAIGON),
            {'facebook_bot_enabled': True, 'bot_schedule': normalize_schedule(OFFICE_HOURS)},
        )

        self.assertEqual(summary['mode'], 'custom')
        self.assertEqual(summary['tone'], 'on')

    @override_settings(DRAFT_REVIEW_ENABLED=True)
    def test_page_list_renders_the_mode_picker(self):
        response = self._page_list_at(
            datetime(2026, 11, 10, 12, 0, tzinfo=SAIGON),
            {'facebook_bot_enabled': True, 'bot_schedule': night_shift_schedule()},
        )

        self.assertContains(response, 'bot-mode bot-mode--wait')
        self.assertContains(response, f"setBotMode('{self.page.page_id}', 'night', this)")
        self.assertContains(response, 'Ngoài ca bot — người trực trả lời')
        self.assertContains(response, 'bot-mode__seg')
        self.assertNotContains(response, 'togglePageBot(')


class BotModeEndpointTests(TestCase):
    setUp = SwitchResyncsConversationsTests.setUp
    make_conversation = SwitchResyncsConversationsTests.make_conversation

    def post_mode(self, mode):
        return self.client.post(
            f'/facebook/pages/{self.page.page_id}/bot-mode/',
            data=json.dumps({'mode': mode}),
            content_type='application/json',
        )

    @override_settings(DRAFT_REVIEW_ENABLED=True)
    def test_night_turns_the_bot_on_with_a_night_schedule(self):
        waiting = self.make_conversation('facebook:khach-dem')

        response = self.post_mode('night')

        self.assertEqual(response.status_code, 200)
        self.page.refresh_from_db()
        self.assertTrue(self.page.metadata['facebook_bot_enabled'])
        self.assertTrue(is_night_shift(self.page.metadata['bot_schedule']))
        waiting.refresh_from_db()
        self.assertEqual(waiting.mode, 'bot')

    def test_always_ignores_a_workspace_default_schedule(self):
        self.company.metadata = {'bot_schedule': normalize_schedule(OFFICE_HOURS)}
        self.company.save(update_fields=['metadata'])
        self.page.metadata = {'facebook_bot_enabled': False, 'bot_schedule': night_shift_schedule()}
        self.page.save(update_fields=['metadata'])

        response = self.post_mode('always')

        self.assertEqual(response.status_code, 200)
        self.page.refresh_from_db()
        self.assertTrue(self.page.metadata['facebook_bot_enabled'])
        self.assertNotIn('bot_schedule', self.page.metadata)
        self.assertIsNone(resolve_bot_schedule(page=self.page))
        self.assertEqual(response.json()['mode'], 'always')

    def test_off_keeps_the_schedule_for_later(self):
        self.page.metadata = {'facebook_bot_enabled': True, 'bot_schedule': night_shift_schedule()}
        self.page.save(update_fields=['metadata'])
        live = self.make_conversation('facebook:dang-bot', mode='bot')

        response = self.post_mode('off')

        self.assertEqual(response.status_code, 200)
        self.page.refresh_from_db()
        self.assertFalse(self.page.metadata['facebook_bot_enabled'])
        self.assertIn('bot_schedule', self.page.metadata)
        live.refresh_from_db()
        self.assertEqual(live.mode, 'human')

    def test_unknown_mode_is_rejected(self):
        response = self.post_mode('turbo')

        self.assertEqual(response.status_code, 400)

    def test_outsider_cannot_change_the_mode(self):
        other = User.objects.create_user(username='nguoi-ngoai', password='mat-khau-rat-dai-000')
        other_company = Company.objects.create(name='Khác', code='khac2', slug='khac2')
        UserRole.objects.create(user=other, company=other_company, role='admin')
        self.client.force_login(other)

        response = self.post_mode('always')

        self.assertIn(response.status_code, (403, 404))
        self.page.refresh_from_db()
        self.assertFalse(self.page.metadata['facebook_bot_enabled'])

    @override_settings(DRAFT_REVIEW_ENABLED=True)
    def test_custom_schedule_with_turn_on_bot_enables_the_switch(self):
        self.page.metadata = {'facebook_bot_enabled': False, 'bot_schedule_ignore_workspace': True}
        self.page.save(update_fields=['metadata'])

        response = self.client.post(
            f'/facebook/pages/{self.page.page_id}/schedule/',
            data=json.dumps({
                'enabled': True,
                'windows': {'mon': [['08:00', '17:30']]},
                'turn_on_bot': True,
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.page.refresh_from_db()
        self.assertTrue(self.page.metadata['facebook_bot_enabled'])
        self.assertNotIn('bot_schedule_ignore_workspace', self.page.metadata)

    def test_schedule_without_turn_on_bot_leaves_the_switch_alone(self):
        self.client.post(
            f'/facebook/pages/{self.page.page_id}/schedule/',
            data=json.dumps({'enabled': True, 'windows': {'mon': [['08:00', '17:30']]}}),
            content_type='application/json',
        )

        self.page.refresh_from_db()
        self.assertFalse(self.page.metadata['facebook_bot_enabled'])
