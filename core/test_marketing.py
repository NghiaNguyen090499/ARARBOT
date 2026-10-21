"""
Nút liên hệ nổi, lời mời giữa bài, báo lead cho sale, trang /marketing/.
"""
import json
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.admin_models import Company, UserRole
from core.marketing_views import classify_source
from core.models import Article, ContactClick, FanpagePost, MarketingLead

LOCMEM_CACHE = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
BASE = dict(
    CACHES=LOCMEM_CACHE,
    CONTACT_MESSENGER_URL='https://m.me/100610188546580',
    CONTACT_ZALO_URL='',
    FANPAGE_COMPANY_SLUG='arar',
    SEO_CANONICAL_HOST='https://asa.arar.vn',
)
EMAIL_ON = dict(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    EMAIL_HOST_USER='bot@arar.vn',
    LEAD_NOTIFY_EMAILS=['sale@arar.vn'],
    DEFAULT_FROM_EMAIL='bot@arar.vn',
)


def run_now(target, args=(), **kwargs):
    return mock.Mock(start=lambda: target(*args))


class SourceTests(TestCase):
    def test_labels(self):
        cases = [
            (('facebook', 'social', ''), 'Fanpage / Facebook'),
            (('facebook', 'paid', ''), 'Quảng cáo Facebook'),
            (('facebook-group', '', ''), 'Nhóm Facebook'),
            (('zalo', 'zalo', ''), 'Zalo'),
            (('', '', 'https://www.google.com/'), 'Google (tự nhiên)'),
            (('', '', 'https://l.facebook.com/l.php'), 'Fanpage / Facebook'),
            (('', '', ''), 'Trực tiếp / không rõ'),
            (('', '', 'https://vnexpress.net/x'), 'Website khác (vnexpress.net)'),
        ]
        for args, label in cases:
            with self.subTest(args=args):
                self.assertEqual(classify_source(*args), label)


@override_settings(**BASE)
class PublicContactTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_click_is_recorded_without_csrf(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post(reverse('contact_click'), json.dumps({
            'channel': 'messenger', 'placement': 'float', 'path': '/huong-dan/x/',
            'utm_source': 'facebook', 'utm_medium': 'social', 'utm_content': 'x',
        }), content_type='application/json')
        self.assertEqual(response.status_code, 204)
        click = ContactClick.objects.get()
        self.assertEqual((click.channel, click.path, click.utm_content), ('messenger', '/huong-dan/x/', 'x'))

    def test_bad_channel_and_hostile_path_rejected(self):
        client = Client()
        self.assertEqual(client.post(reverse('contact_click'), json.dumps({'channel': 'evil'}),
                                     content_type='application/json').status_code, 400)
        client.post(reverse('contact_click'), json.dumps({'channel': 'zalo', 'path': '//evil.com/x'}),
                    content_type='application/json')
        self.assertEqual(ContactClick.objects.get().path, '')

    def test_clicks_are_rate_limited_per_ip(self):
        client = Client()
        for _ in range(40):
            client.post(reverse('contact_click'), json.dumps({'channel': 'zalo'}), content_type='application/json')
        self.assertEqual(ContactClick.objects.count(), 30)

    def test_float_buttons_on_public_pages_only(self):
        for path in ('/', '/giai-phap/', '/huong-dan/', '/giai-phap/spa-tham-my/'):
            with self.subTest(path=path):
                body = Client().get(path).content.decode()
                self.assertIn('id="contactFloat"', body)
                self.assertIn('href="https://m.me/100610188546580"', body)
                self.assertNotIn('data-contact="zalo"', body, 'chưa cấu hình Zalo thì không hiện nút Zalo')
                self.assertIn('contact-tracking.js', body)

    @override_settings(CONTACT_ZALO_URL='https://zalo.me/0900000000')
    def test_zalo_button_appears_when_configured(self):
        self.assertIn('href="https://zalo.me/0900000000"', Client().get('/').content.decode())

    def test_mid_article_cta_sits_before_the_third_h2(self):
        article = Article.objects.filter(status='published').first()
        body = Client().get(f'/huong-dan/{article.slug}/').content.decode()
        self.assertEqual(body.count('class="art-cta"'), 1)
        h2s = [b['text'] for b in article.blocks if b['type'] == 'h2']
        cta_at = body.index('class="art-cta"')
        self.assertLess(body.index(h2s[1]), cta_at)
        self.assertLess(cta_at, body.index(h2s[2]))
        self.assertIn('data-placement="inline"', body)


@override_settings(**BASE)
class LeadNotifyTests(TestCase):
    def setUp(self):
        cache.clear()

    def _submit(self):
        return Client().post(reverse('submit_lead'), {
            'name': 'Chủ Shop', 'phone': '0912345678', 'volume': '50_200', 'landing_path': '/huong-dan/x/',
        }, content_type='application/json')

    @override_settings(**EMAIL_ON)
    def test_sale_gets_an_email_right_away(self):
        with mock.patch('threading.Thread', side_effect=run_now):
            self._submit()
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Chủ Shop', mail.outbox[0].subject)
        self.assertIn('/marketing/', mail.outbox[0].body)
        self.assertEqual(mail.outbox[0].to, ['sale@arar.vn'])

    def test_missing_email_config_is_logged_not_silent(self):
        with mock.patch('threading.Thread', side_effect=run_now), \
                self.assertLogs('core.lead_capture', level='WARNING') as logs:
            self._submit()
        self.assertTrue(any('chưa cấu hình email' in line for line in logs.output))

    @override_settings(**EMAIL_ON)
    def test_morning_reminder_lists_stale_leads(self):
        old = MarketingLead.objects.create(name='Khách Cũ', phone='0912345678')
        MarketingLead.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=3))
        MarketingLead.objects.create(name='Khách Mới', phone='0912345679')
        call_command('lead_followup_reminder', stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Khách Cũ', mail.outbox[0].body)
        self.assertNotIn('Khách Mới', mail.outbox[0].body)


@override_settings(**BASE)
class DashboardTests(TestCase):
    def setUp(self):
        cache.clear()
        User = get_user_model()
        owner = User.objects.create_user('owner@arar.vn', 'owner@arar.vn', 'pw-test-123')
        company = Company.objects.create(name='ARAR', code='ARAR', slug='arar', created_by=owner)
        self.users = {}
        for role in ('manager', 'agent', 'viewer'):
            user = User.objects.create_user(f'{role}@arar.vn', f'{role}@arar.vn', 'pw-test-123')
            UserRole.objects.create(user=user, company=company, role=role, created_by=owner)
            self.users[role] = user
        self.stale = MarketingLead.objects.create(name='Lead Cũ', phone='0912345678', utm_source='zalo',
                                                  utm_medium='zalo', landing_path='/')
        MarketingLead.objects.filter(pk=self.stale.pk).update(created_at=timezone.now() - timedelta(days=2))
        FanpagePost.objects.create(
            kind='article', source_key='article:x', message='BÀI FANPAGE\nnội dung', status='published',
            published_at=timezone.now(),
            link='https://asa.arar.vn/huong-dan/x/?utm_source=facebook&utm_medium=social&utm_content=x',
        )
        MarketingLead.objects.create(name='Từ Fanpage', phone='0912345670', utm_source='facebook',
                                     utm_medium='social', utm_content='x', landing_path='/huong-dan/x/')
        ContactClick.objects.create(channel='messenger', path='/huong-dan/x/', utm_source='facebook', utm_content='x')

    def client_for(self, role):
        client = Client()
        client.force_login(self.users[role])
        return client

    def test_access(self):
        self.assertEqual(self.client_for('agent').get(reverse('marketing_dashboard')).status_code, 200)
        self.assertEqual(self.client_for('viewer').get(reverse('marketing_dashboard')).status_code, 403)

    def test_dashboard_numbers_and_stale_warning(self):
        response = self.client_for('manager').get(reverse('marketing_dashboard'), {'days': 7})
        ctx = response.context
        self.assertEqual(ctx['totals']['leads'], 2)
        self.assertEqual(ctx['totals']['clicks'], 1)
        self.assertEqual(ctx['totals']['stale'], 1)
        self.assertEqual(ctx['fanpage_rows'][0]['leads'], 1)
        self.assertEqual(ctx['fanpage_rows'][0]['clicks'], 1)
        self.assertIn('Fanpage / Facebook', [r['label'] for r in ctx['lead_sources']])
        self.assertContains(response, 'chưa ai xử lý')
        self.assertContains(response, 'mk-stale')

    def test_nav_badge_counts_new_leads(self):
        body = self.client_for('agent').get(reverse('marketing_dashboard')).content.decode()
        self.assertIn('nav-badge', body)
        self.assertIn('title="Lead mới chưa xử lý">2<', body)

    def test_manager_marks_lead_contacted(self):
        self.client_for('manager').post(reverse('marketing_lead_update'), {'lead_id': self.stale.pk, 'status': 'contacted'})
        self.stale.refresh_from_db()
        self.assertEqual(self.stale.status, 'contacted')
        self.assertEqual(self.stale.handled_by, self.users['manager'])
        self.assertIsNotNone(self.stale.contacted_at)

    def test_agent_cannot_change_leads(self):
        response = self.client_for('agent').post(reverse('marketing_lead_update'), {'lead_id': self.stale.pk, 'status': 'won'})
        self.assertEqual(response.status_code, 403)
        self.stale.refresh_from_db()
        self.assertEqual(self.stale.status, 'new')
