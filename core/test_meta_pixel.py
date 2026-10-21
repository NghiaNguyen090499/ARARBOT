"""
Meta Pixel + Conversions API cho quảng cáo Facebook.

Ba điều phải giữ: chưa cấu hình thì không có gì chạy; dữ liệu cá nhân rời máy
chủ ở dạng đã băm; và trình duyệt với server dùng chung một event_id để Meta
không đếm một lead thành hai.
"""
import hashlib
from unittest import mock

from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core import meta_capi
from core.csp import build_csp, directive
from core.models import MarketingLead


class MetaPixelCspTests(TestCase):
    def test_csp_is_not_widened_without_pixel(self):
        csp = build_csp('ga4')
        self.assertNotIn('facebook', csp)

    def test_pixel_hosts_are_allowed_when_pixel_is_on(self):
        csp = build_csp('ga4', meta_pixel=True)
        self.assertIn('https://connect.facebook.net', directive(csp, 'script-src'))
        self.assertIn('https://www.facebook.com', directive(csp, 'connect-src'))
        # Bật Pixel không được làm rơi host của GA4.
        self.assertIn('https://www.googletagmanager.com', directive(csp, 'script-src'))


class MetaPixelTemplateTests(TestCase):
    @override_settings(META_PIXEL_ID='')
    def test_nothing_is_injected_when_not_configured(self):
        body = Client().get('/').content.decode('utf-8')
        self.assertNotIn('fbevents.js', body)

    @override_settings(META_PIXEL_ID='1234567890')
    def test_public_pages_carry_the_pixel(self):
        for path in ('/', '/giai-phap/', '/huong-dan/'):
            with self.subTest(path=path):
                body = Client().get(path).content.decode('utf-8')
                self.assertIn('fbevents.js', body)
                self.assertIn("fbq('init', '1234567890')", body)

    @override_settings(META_PIXEL_ID='1234567890', ANALYTICS_PROVIDER='')
    def test_privacy_policy_discloses_the_pixel(self):
        body = Client().get('/privacy-policy/').content.decode('utf-8')
        self.assertIn('Meta Pixel', body)
        self.assertNotIn('no third-party analytics or advertising scripts', body)

    @override_settings(FACEBOOK_DOMAIN_VERIFICATION='abc123xyz')
    def test_domain_verification_tag_on_home(self):
        body = Client().get('/').content.decode('utf-8')
        self.assertIn('<meta name="facebook-domain-verification" content="abc123xyz">', body)

    @override_settings(META_PIXEL_ID='1234567890')
    def test_console_does_not_ship_the_pixel(self):
        body = Client().get(reverse('login')).content.decode('utf-8')
        self.assertNotIn('fbevents.js', body)


class LeadEventTests(TestCase):
    def _lead(self, **overrides):
        data = {'name': 'Nguyễn Văn A', 'phone': '0912345678', 'email': 'A@Example.com '}
        data.update(overrides)
        return MarketingLead.objects.create(**data)

    def test_phone_is_converted_to_country_code(self):
        self.assertEqual(meta_capi.phone_to_e164_digits('0912345678'), '84912345678')
        self.assertEqual(meta_capi.phone_to_e164_digits('84912345678'), '84912345678')

    def test_personal_data_is_hashed_never_sent_raw(self):
        lead = self._lead(industry='spa-tham-my')
        event = meta_capi.build_lead_event(lead, client_ip='1.2.3.4', user_agent='UA')

        self.assertEqual(event['event_name'], 'Lead')
        self.assertEqual(event['event_id'], f'lead-{lead.id}')
        self.assertEqual(event['action_source'], 'website')
        user = event['user_data']
        self.assertEqual(user['ph'], [hashlib.sha256(b'84912345678').hexdigest()])
        self.assertEqual(user['em'], [hashlib.sha256(b'a@example.com').hexdigest()])
        self.assertEqual(user['client_ip_address'], '1.2.3.4')
        self.assertNotIn('0912345678', str(event))
        self.assertNotIn('Nguyễn', str(event))
        self.assertEqual(event['custom_data']['content_category'], 'spa-tham-my')

    def test_email_is_omitted_when_missing(self):
        event = meta_capi.build_lead_event(self._lead(email=''))
        self.assertNotIn('em', event['user_data'])


LOCMEM_CACHE = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}


@override_settings(CACHES=LOCMEM_CACHE)
class LeadSubmitMetaTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client()
        self.url = reverse('submit_lead')

    def _post(self):
        return self.client.post(self.url, {
            'name': 'Nguyễn Văn A',
            'phone': '0912345678',
            'volume': '50_200',
            'landing_path': '/huong-dan/',
        }, content_type='application/json')

    def test_response_carries_event_id_matching_the_lead(self):
        response = self._post()
        lead = MarketingLead.objects.get()
        self.assertEqual(response.json()['event_id'], f'lead-{lead.id}')

    @override_settings(META_PIXEL_ID='', META_CAPI_ACCESS_TOKEN='')
    def test_nothing_is_sent_when_not_configured(self):
        with mock.patch('core.meta_capi.requests.post') as post:
            self._post()
        post.assert_not_called()

    @override_settings(META_PIXEL_ID='1234567890', META_CAPI_ACCESS_TOKEN='tok', META_CAPI_TEST_EVENT_CODE='TEST1')
    def test_server_event_uses_the_same_event_id(self):
        # Chạy luồng nền ngay tại chỗ để test thấy được lời gọi.
        def run_now(target, args=(), **kwargs):
            return mock.Mock(start=lambda: target(*args))

        with mock.patch('core.meta_capi.threading.Thread', side_effect=run_now), \
                mock.patch('core.meta_capi.requests.post') as post:
            post.return_value.status_code = 200
            response = self._post()

        post.assert_called_once()
        url = post.call_args.args[0]
        payload = post.call_args.kwargs['json']
        self.assertIn('/1234567890/events', url)
        self.assertEqual(payload['test_event_code'], 'TEST1')
        self.assertEqual(payload['data'][0]['event_id'], response.json()['event_id'])
        self.assertEqual(payload['data'][0]['event_source_url'], 'http://testserver/huong-dan/')

    @override_settings(META_PIXEL_ID='1234567890', META_CAPI_ACCESS_TOKEN='tok')
    def test_meta_failure_does_not_break_the_form(self):
        def run_now(target, args=(), **kwargs):
            return mock.Mock(start=lambda: target(*args))

        with mock.patch('core.meta_capi.threading.Thread', side_effect=run_now), \
                mock.patch('core.meta_capi.requests.post', side_effect=meta_capi.requests.ConnectionError):
            response = self._post()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['ok'])
        self.assertEqual(MarketingLead.objects.count(), 1)
