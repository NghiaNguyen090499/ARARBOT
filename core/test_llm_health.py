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


class HealthStateTests(TestCase):
    def setUp(self):
        cache.delete(llm_health.CACHE_KEY)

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

    def test_banner_shows_on_every_console_page_while_degraded(self):
        llm_health.record_failure(402)
        for name in ('sales_dashboard', 'customer_list'):
            r = self.client_for(self.sale_a).get(reverse(name))
            self.assertContains(r, 'AI đọc hội thoại đang lỗi')
            self.assertContains(r, 'Hãy báo quản trị viên')
        self.assertContains(self.client_for(self.root).get(reverse('customer_list')), 'trang Credits')

    def test_no_banner_when_healthy_or_logged_out(self):
        self.assertNotContains(self.client_for(self.sale_a).get(reverse('customer_list')), 'llm-alert')
        llm_health.record_failure(402)
        self.assertNotContains(self.client.get(reverse('login')), 'llm-alert')

    def test_recovery_reminder_is_for_superusers_only(self):
        llm_health.record_failure(402)
        llm_health.record_success()
        self.assertContains(self.client_for(self.root).get(reverse('customer_list')), '--since-outage')
        self.assertNotContains(self.client_for(self.sale_a).get(reverse('customer_list')), 'llm-alert')


class BackfillSinceOutageTests(TestCase):
    def setUp(self):
        cache.delete(llm_health.CACHE_KEY)

    def test_since_outage_without_an_outage_explains_itself(self):
        from django.core.management.base import CommandError
        with self.assertRaisesMessage(CommandError, 'Không có sự cố AI'):
            call_command('backfill_customer_profiles', '--since-outage', '--dry-run', stdout=StringIO())

    def test_since_outage_uses_the_recorded_start(self):
        llm_health.record_failure(402)
        llm_health.record_success()
        out = StringIO()
        call_command('backfill_customer_profiles', '--since-outage', '--dry-run', stdout=out)
        self.assertIn('Từ:', out.getvalue())

    def test_since_accepts_a_plain_date(self):
        out = StringIO()
        call_command('backfill_customer_profiles', '--since', '2026-09-30', '--dry-run', stdout=out)
        self.assertIn('Từ: 00:00 30/09/2026', out.getvalue())
