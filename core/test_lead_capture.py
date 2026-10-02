"""
Kiểm tra phần "SEO ra tiền": trang chủ có nội dung, form nhận lead, và các
tín hiệu cho crawler.

Mỗi test ở đây gắn với một lỗ hổng cụ thể đã tìm thấy khi soi hiện trạng, nên
nếu ai đó vô tình lùi lại trạng thái cũ thì test sẽ nói rõ mất cái gì.
"""
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core.lead_capture import normalize_phone
from core.models import MarketingLead

LOCMEM_CACHE = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'lead-capture-tests',
    }
}


class PhoneNormalizationTests(TestCase):
    def test_accepts_the_shapes_people_actually_type(self):
        for raw in ['0912345678', '09 1234 5678', '091.234.5678', '+84912345678',
                    '84912345678', '(091) 234-5678']:
            self.assertEqual(normalize_phone(raw), '0912345678', raw)

    def test_accepts_landline(self):
        self.assertEqual(normalize_phone('02838221234'), '02838221234')

    def test_rejects_rubbish(self):
        for raw in ['', '123', '0812345678a', '0012345678', 'abcdefghij', '091234567']:
            self.assertEqual(normalize_phone(raw), '', raw)


@override_settings(CACHES=LOCMEM_CACHE)
class LeadCaptureTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client()
        self.url = reverse('submit_lead')

    def _post(self, **overrides):
        payload = {
            'name': 'Nguyễn Văn A',
            'phone': '0912345678',
            'volume': '50_200',
            'landing_path': '/',
        }
        payload.update(overrides)
        return self.client.post(self.url, payload, content_type='application/json')

    def test_valid_submission_creates_a_lead(self):
        response = self._post(
            business_name='Spa Hoa Mai',
            industry='spa-tham-my',
            note='3 fanpage, tối khách nhắn nhiều',
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['ok'])

        lead = MarketingLead.objects.get()
        self.assertEqual(lead.name, 'Nguyễn Văn A')
        self.assertEqual(lead.phone, '0912345678')
        self.assertEqual(lead.industry, 'spa-tham-my')
        self.assertEqual(lead.volume, '50_200')
        self.assertEqual(lead.status, 'new')

    def test_source_is_stored_so_seo_can_be_attributed(self):
        """Không lưu nguồn thì sau này không trả lời được kênh nào ra khách."""
        self._post(
            utm_source='google',
            utm_medium='organic',
            utm_campaign='giai-phap-spa',
            landing_path='/giai-phap/spa-tham-my/',
        )
        lead = MarketingLead.objects.get()
        self.assertEqual(lead.utm_source, 'google')
        self.assertEqual(lead.utm_medium, 'organic')
        self.assertEqual(lead.utm_campaign, 'giai-phap-spa')
        self.assertEqual(lead.landing_path, '/giai-phap/spa-tham-my/')

    def test_ip_is_hashed_never_stored_raw(self):
        self._post(REMOTE_ADDR='203.0.113.9')
        lead = MarketingLead.objects.get()
        self.assertEqual(len(lead.ip_hash), 64)
        self.assertNotIn('203.0.113.9', lead.ip_hash)

    def test_bad_phone_is_rejected_without_creating_a_lead(self):
        response = self._post(phone='123')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()['ok'])
        self.assertFalse(MarketingLead.objects.exists())

    def test_missing_name_is_rejected(self):
        response = self._post(name='')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(MarketingLead.objects.exists())

    def test_unknown_industry_slug_is_dropped_not_stored(self):
        self._post(industry='khong-ton-tai')
        self.assertEqual(MarketingLead.objects.get().industry, '')

    def test_honeypot_looks_successful_but_stores_nothing(self):
        """Bot không nên biết mình bị chặn, nhưng cũng không được vào DB."""
        response = self._post(website='http://spam.example')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['ok'])
        self.assertFalse(MarketingLead.objects.exists())

    def test_rate_limited_per_ip(self):
        for index in range(5):
            self.assertEqual(self._post(name=f'Khách {index}').status_code, 200)
        blocked = self._post(name='Lượt thứ sáu')
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(MarketingLead.objects.count(), 5)

    def test_get_is_not_allowed(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)

    def test_form_post_without_js_redirects_back_to_the_page(self):
        response = self.client.post(self.url, {
            'name': 'Trần Thị B',
            'phone': '0987654321',
            'landing_path': '/giai-phap/nha-hang-fb/',
        })
        self.assertEqual(response.status_code, 302)
        self.assertIn('/giai-phap/nha-hang-fb/?lead=ok', response['Location'])

    def test_open_redirect_is_not_possible_via_landing_path(self):
        response = self.client.post(self.url, {
            'name': 'Trần Thị B',
            'phone': '0987654321',
            'landing_path': 'https://evil.example/phish',
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response['Location'].startswith('/?lead=ok'))
        # Và cũng không lưu URL của người ngoài vào DB.
        self.assertEqual(MarketingLead.objects.get().landing_path, '')


class PublicPageConversionTests(TestCase):
    def test_root_serves_marketing_content_to_anonymous_visitors(self):
        response = Client().get('/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'cơ hội bán hàng')

    def test_root_carries_a_lead_form(self):
        body = Client().get('/').content.decode('utf-8')
        self.assertIn(reverse('submit_lead'), body)
        self.assertIn('name="phone"', body)

    def test_industry_pages_carry_a_prefilled_lead_form(self):
        body = Client().get(
            reverse('industry_landing', args=['spa-tham-my'])
        ).content.decode('utf-8')
        self.assertIn(reverse('submit_lead'), body)
        self.assertIn('value="spa-tham-my"', body)

    def test_no_cta_points_at_another_domain(self):
        """CTA cũ đẩy người quan tâm ra chat.mobilecity.vn — không được quay lại."""
        body = Client().get('/').content.decode('utf-8')
        self.assertNotIn('chat.mobilecity.vn', body)


class CrawlerSignalTests(TestCase):
    def test_sitemap_carries_lastmod(self):
        body = Client().get('/sitemap.xml').content.decode('utf-8')
        self.assertIn('<lastmod>', body)

    def test_sitemap_advertises_the_root(self):
        body = Client().get('/sitemap.xml').content.decode('utf-8')
        self.assertRegex(body, r'<loc>https://[^<]+/</loc>')

    def test_agent_uploads_are_never_indexable(self):
        """Route ảnh phải public cho Facebook/Zalo tải, nhưng không được index."""
        response = Client().get('/uploads/agent/abc.jpg')
        self.assertEqual(response.status_code, 404)
        self.assertIn('noindex', response.get('X-Robots-Tag', ''))

    def test_robots_does_not_block_agent_uploads(self):
        """Chặn crawl thì bộ tải file của Facebook/Zalo cũng có thể bị chặn."""
        body = Client().get('/robots.txt').content.decode('utf-8')
        self.assertNotIn('Disallow: /uploads/', body)


@override_settings(
    ANALYTICS_PROVIDER='ga4',
    GA4_MEASUREMENT_ID='G-TEST12345',
    GOOGLE_SITE_VERIFICATION='verify-token-abc',
)
class AnalyticsWiringTests(TestCase):
    def test_public_page_renders_analytics_when_configured(self):
        body = Client().get('/').content.decode('utf-8')
        self.assertIn('G-TEST12345', body)
        self.assertIn('verify-token-abc', body)

    @override_settings(ANALYTICS_PROVIDER='', GA4_MEASUREMENT_ID='')
    def test_nothing_is_injected_when_not_configured(self):
        body = Client().get('/').content.decode('utf-8')
        self.assertNotIn('googletagmanager', body)


class ConsolePrivacyTests(TestCase):
    def test_console_pages_do_not_ship_analytics(self):
        """Đo lường chỉ dành cho trang public: console là dữ liệu hội thoại của khách."""
        with override_settings(ANALYTICS_PROVIDER='ga4', GA4_MEASUREMENT_ID='G-TEST12345'):
            body = Client().get(reverse('login')).content.decode('utf-8')
        self.assertNotIn('G-TEST12345', body)
