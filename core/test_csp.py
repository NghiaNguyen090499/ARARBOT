"""
Kiểm tra CSP không chặn chính những thứ hệ thống đang dùng.

Loại lỗi này không làm trang đổ: HTTP vẫn 200, HTML vẫn đúng, chỉ trình duyệt
của khách chặn im lặng. Nên nó phải có test.
"""
from django.test import Client, TestCase, override_settings

from core.csp import GOOGLE_AUTH_ORIGIN, build_csp, directive


class CspBuilderTests(TestCase):
    def test_google_login_is_allowed_in_form_action(self):
        """Form POST tới /auth/google/start/ rồi redirect sang accounts.google.com.

        Chrome áp form-action cho cả chuỗi redirect, nên thiếu origin này là
        đăng nhập Google bị chặn — mà thông báo lỗi chỉ ra URL cùng origin.
        """
        form_action = directive(build_csp(''), 'form-action')
        self.assertIn("'self'", form_action)
        self.assertIn(GOOGLE_AUTH_ORIGIN, form_action)

    def test_ga4_hosts_are_allowed_when_ga4_is_on(self):
        csp = build_csp('ga4')
        self.assertIn('https://www.googletagmanager.com', directive(csp, 'script-src'))
        connect = directive(csp, 'connect-src')
        self.assertIn('https://www.google-analytics.com', connect)
        self.assertIn('https://*.google-analytics.com', connect)

    def test_plausible_host_is_allowed_when_plausible_is_on(self):
        csp = build_csp('plausible')
        self.assertIn('https://plausible.io', directive(csp, 'script-src'))
        self.assertIn('https://plausible.io', directive(csp, 'connect-src'))

    def test_analytics_hosts_are_not_opened_when_analytics_is_off(self):
        """Tắt đo lường thì không nới CSP — không mở sẵn cửa không dùng."""
        csp = build_csp('')
        self.assertNotIn('googletagmanager', csp)
        self.assertNotIn('google-analytics', csp)
        self.assertNotIn('plausible', csp)

    def test_provider_case_and_whitespace_do_not_matter(self):
        self.assertEqual(build_csp('  GA4 '), build_csp('ga4'))

    def test_unknown_provider_falls_back_to_the_narrow_policy(self):
        self.assertEqual(build_csp('matomo'), build_csp(''))

    def test_hardening_directives_survive_every_provider(self):
        for provider in ['', 'ga4', 'plausible']:
            csp = build_csp(provider)
            self.assertEqual(directive(csp, 'object-src'), "'none'")
            self.assertEqual(directive(csp, 'frame-ancestors'), "'none'")
            self.assertEqual(directive(csp, 'base-uri'), "'self'")
            self.assertEqual(directive(csp, 'default-src'), "'self'")

    def test_lead_form_stays_postable(self):
        """Form thu lead post về cùng origin — không được vô tình bị siết."""
        self.assertIn("'self'", directive(build_csp('ga4'), 'form-action'))


class CspDirectiveParsingTests(TestCase):
    def test_reads_the_named_directive_only(self):
        csp = "default-src 'self'; script-src 'self' https://a.example; connect-src 'self'"
        self.assertEqual(directive(csp, 'script-src'), "'self' https://a.example")
        self.assertEqual(directive(csp, 'default-src'), "'self'")

    def test_does_not_match_a_directive_by_prefix(self):
        """'script-src' không được khớp nhầm 'script-src-elem'."""
        csp = "script-src-elem 'self' https://b.example"
        self.assertEqual(directive(csp, 'script-src'), '')

    def test_missing_directive_returns_empty(self):
        self.assertEqual(directive("default-src 'self'", 'form-action'), '')


class CspHeaderTests(TestCase):
    @override_settings(CONTENT_SECURITY_POLICY=build_csp('ga4'))
    def test_header_is_sent_on_a_public_page(self):
        response = Client().get('/')
        self.assertIn('https://www.googletagmanager.com', response['Content-Security-Policy'])

    def test_no_header_when_policy_is_empty(self):
        """Ở dev CSP tắt, không được gửi header rỗng."""
        with override_settings(CONTENT_SECURITY_POLICY=''):
            response = Client().get('/')
        self.assertNotIn('Content-Security-Policy', response)
