"""
Lỗi LLM không còn im lặng (core/llm_health.py).

Sự cố 30/09–02/10/2026: OpenRouter trả 402 cho mọi lượt suốt hai ngày rưỡi,
hồ sơ khách lặng lẽ rơi về bảng từ khoá và không ai biết.
"""
from io import StringIO
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from . import llm_health, profile_extraction
from .test_sales import SalesTenantFixture


def _response(status, text='{}'):
    r = MagicMock()
    r.status_code = status
    r.text = text
    return r


def _fail(times=llm_health.ALERT_MIN_FAILURES, status=402):
    for _ in range(times):
        llm_health.record_failure(status)


class HealthStateTests(TestCase):
    def setUp(self):
        cache.delete(llm_health.CACHE_KEY)
        patcher = patch.object(llm_health, '_schedule_backfill')
        self.schedule_backfill = patcher.start()
        self.addCleanup(patcher.stop)

    def test_failure_then_recovery_keeps_the_outage_window(self):
        self.assertFalse(llm_health.status()['degraded'])
        llm_health.record_failure(402, 'requires more credits')
        llm_health.record_failure(402, 'requires more credits')
        state = llm_health.status()
        self.assertTrue(state['degraded'])
        self.assertEqual(state['failures'], 2)
        self.assertIn('hết tiền', state['reason'])
        start = state['since']

        llm_health.record_success()
        state = llm_health.status()
        self.assertFalse(state['degraded'])
        self.assertEqual(state['recovered_outage']['start'], start)
        self.assertEqual(llm_health.last_outage_start(), start)

        llm_health.mark_outage_backfilled()
        self.assertIsNone(llm_health.status()['recovered_outage'])

    def test_recovery_schedules_the_backfill_once(self):
        llm_health.record_failure(400)
        llm_health.record_success()
        llm_health.record_success()
        self.schedule_backfill.assert_called_once_with()

    def test_a_single_failure_does_not_raise_the_alert(self):
        llm_health.record_failure(400)
        self.assertTrue(llm_health.status()['degraded'])
        self.assertFalse(llm_health.status()['alert'])
        _fail(llm_health.ALERT_MIN_FAILURES - 1)
        self.assertTrue(llm_health.status()['alert'])

    def test_window_is_open_ended_while_the_outage_lasts(self):
        llm_health.record_failure(402)
        start, end = llm_health.last_outage_window()
        self.assertIsNotNone(start)
        self.assertIsNone(end)
        llm_health.record_success()
        self.assertGreaterEqual(llm_health.last_outage_window()[1], start)

    @override_settings(PROFILE_EXTRACTION_RETRY_ATTEMPTS=1)
    def test_region_rejection_400_is_retried(self):
        rejected = _response(400, '{"error":{"message":"Provider returned error","metadata":{"raw":'
                                   '"User location is not supported for the API use."}}}')
        ok = _response(200)
        with patch.object(profile_extraction.requests, 'post', side_effect=[rejected, ok]), \
                patch('time.sleep'):
            self.assertIs(profile_extraction._post_with_retry('https://x', {}, {}, 5, 'm'), ok)
        self.assertFalse(llm_health.status()['degraded'])

    @override_settings(PROFILE_EXTRACTION_RETRY_ATTEMPTS=1)
    def test_other_400s_are_not_retried(self):
        with patch.object(profile_extraction.requests, 'post', return_value=_response(400, 'bad schema')) as post:
            self.assertIsNone(profile_extraction._post_with_retry('https://x', {}, {}, 5, 'm'))
        self.assertEqual(post.call_count, 1)

    @override_settings(PROFILE_EXTRACTION_RETRY_ATTEMPTS=0)
    def test_retry_loop_records_the_provider_error(self):
        with patch.object(profile_extraction.requests, 'post', return_value=_response(402, 'requires more credits')):
            self.assertIsNone(profile_extraction._post_with_retry('https://x', {}, {}, 5, 'm'))
        self.assertEqual(llm_health.status()['status'], 402)

    def test_non_retryable_error_is_recorded_too(self):
        with patch.object(profile_extraction.requests, 'post', return_value=_response(401, 'bad key')):
            profile_extraction._post_with_retry('https://x', {}, {}, 5, 'm')
        self.assertIn('không hợp lệ', llm_health.status()['reason'])

    def test_successful_json_call_clears_the_alert(self):
        llm_health.record_failure(402)
        ok = _response(200)
        ok.json.return_value = {'choices': [{'message': {'content': '{"a": 1}'}}]}
        with patch.object(profile_extraction, 'openai_api_key', return_value='k'), \
                patch.object(profile_extraction, 'validate_outbound_url', return_value=(True, '')), \
                patch.object(profile_extraction, '_post_with_retry', return_value=ok):
            self.assertEqual(profile_extraction.call_openai_json('s', 'u', 'n', {}), {'a': 1})
        self.assertFalse(llm_health.status()['degraded'])


class HealthBannerTests(SalesTenantFixture):
    def setUp(self):
        cache.delete(llm_health.CACHE_KEY)
        patcher = patch.object(llm_health, '_schedule_backfill')
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_banner_shows_on_every_console_page_while_degraded(self):
        _fail()
        for name in ('sales_dashboard', 'customer_list'):
            r = self.client_for(self.sale_a).get(reverse(name))
            self.assertContains(r, 'AI đọc hội thoại đang lỗi')
            self.assertContains(r, 'Hãy báo quản trị viên')
        self.assertContains(self.client_for(self.root).get(reverse('customer_list')), 'trang Credits')

    def test_no_banner_when_healthy_or_logged_out(self):
        self.assertNotContains(self.client_for(self.sale_a).get(reverse('customer_list')), 'llm-alert')
        _fail()
        self.assertNotContains(self.client.get(reverse('login')), 'llm-alert')

    def test_no_banner_for_a_one_off_failure(self):
        llm_health.record_failure(400)
        self.assertNotContains(self.client_for(self.root).get(reverse('customer_list')), 'llm-alert')

    def test_no_reminder_after_recovery_the_backfill_runs_itself(self):
        _fail()
        llm_health.record_success()
        self.assertNotContains(self.client_for(self.root).get(reverse('customer_list')), 'llm-alert')


class BackfillSinceOutageTests(SalesTenantFixture):
    def setUp(self):
        cache.delete(llm_health.CACHE_KEY)
        patcher = patch.object(llm_health, '_schedule_backfill')
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_since_outage_without_an_outage_explains_itself(self):
        from django.core.management.base import CommandError
        with self.assertRaisesMessage(CommandError, 'Không có sự cố AI'):
            call_command('backfill_customer_profiles', '--since-outage', '--dry-run', stdout=StringIO())

    def test_since_outage_uses_the_recorded_start(self):
        llm_health.record_failure(402)
        llm_health.record_success()
        out = StringIO()
        call_command('backfill_customer_profiles', '--since-outage', '--dry-run', stdout=out)
        self.assertIn('Khung sự cố:', out.getvalue())

    def test_since_outage_only_takes_conversations_with_messages_in_the_window(self):
        from datetime import timedelta

        from django.utils import timezone

        from .models import Conversation, Message

        now = timezone.now()

        def conversation(session_id, *message_times):
            Conversation.objects.create(
                session_id=session_id, company=self.company_a, channel='web',
                last_message_at=max(message_times),
            )
            for ts in message_times:
                Message.objects.create(session_id=session_id, direction='in', text='xin chào', ts=ts)

        llm_health._write({'ok': True, 'last_outage': {
            'start': (now - timedelta(hours=5)).isoformat(),
            'end': (now - timedelta(hours=5) + timedelta(seconds=2)).isoformat(),
            'status': 400, 'failures': 1,
        }})
        conversation('hit', now - timedelta(hours=5, minutes=2))           # đọc trong sự cố
        conversation('hit-then-more', now - timedelta(hours=5, minutes=1), now)
        conversation('after', now - timedelta(hours=1))                    # đọc bằng mô hình
        conversation('before', now - timedelta(days=2))

        out = StringIO()
        call_command('backfill_customer_profiles', '--since-outage', '--dry-run', stdout=out)
        self.assertIn('Số hội thoại sẽ quét: 2 / 2', out.getvalue())

    def test_since_accepts_a_plain_date(self):
        out = StringIO()
        call_command('backfill_customer_profiles', '--since', '2026-09-30', '--dry-run', stdout=out)
        self.assertIn('Từ: 00:00 30/09/2026', out.getvalue())
