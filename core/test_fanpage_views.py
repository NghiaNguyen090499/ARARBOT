"""
Trang /fanpage/: phân quyền "soạn ≠ duyệt" và các thao tác trên giao diện.

Graph API luôn được giả lập; không test nào gửi gì lên Facebook thật.
"""
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.admin_models import Company, UserRole
from core.models import FanpagePost, MarketingLead

LOCMEM_CACHE = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
SETTINGS = dict(
    CACHES=LOCMEM_CACHE,
    META_PAGE_ID='999',
    META_PAGE_TOKEN='system-user-token',
    FANPAGE_COMPANY_SLUG='arar',
    SEO_CANONICAL_HOST='https://asa.arar.vn',
)


def fake_response(payload, status=200):
    response = mock.Mock(status_code=status)
    response.json.return_value = payload
    return response


@override_settings(**SETTINGS)
class FanpageViewTests(TestCase):
    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.owner = User.objects.create_user('owner@arar.vn', 'owner@arar.vn', 'pw-test-123')
        self.company = Company.objects.create(name='ARAR', code='ARAR', slug='arar', created_by=self.owner)
        self.users = {}
        for role in ('admin', 'manager', 'agent', 'viewer'):
            user = User.objects.create_user(f'{role}@arar.vn', f'{role}@arar.vn', 'pw-test-123')
            UserRole.objects.create(user=user, company=self.company, role=role, created_by=self.owner)
            self.users[role] = user
        self.outsider = User.objects.create_user('khach@shop.vn', 'khach@shop.vn', 'pw-test-123')
        self.draft = FanpagePost.objects.create(kind='tip', source_key='tip:a:1', message='Mẹo cũ')
        self.url = reverse('fanpage')
        self.action_url = reverse('fanpage_action')

    def client_for(self, user):
        client = Client()
        client.force_login(user)
        return client

    def act(self, user, **data):
        return self.client_for(user).post(self.action_url, data)

    # ---------------------------------------------------------- xem trang
    def test_anonymous_is_sent_to_login(self):
        response = Client().get(self.url)
        self.assertEqual(response.status_code, 302)

    def test_who_can_see_the_page(self):
        for role in ('admin', 'manager', 'agent'):
            with self.subTest(role=role):
                self.assertEqual(self.client_for(self.users[role]).get(self.url).status_code, 200)
        self.assertEqual(self.client_for(self.users['viewer']).get(self.url).status_code, 403)
        self.assertEqual(self.client_for(self.outsider).get(self.url).status_code, 403)

    @override_settings(FANPAGE_COMPANY_SLUG='')
    def test_without_company_only_superuser_gets_in(self):
        self.assertEqual(self.client_for(self.users['admin']).get(self.url).status_code, 403)
        boss = get_user_model().objects.create_superuser('boss', 'boss@arar.vn', 'pw-test-123')
        self.assertEqual(self.client_for(boss).get(self.url).status_code, 200)

    def test_every_tab_renders(self):
        client = self.client_for(self.users['admin'])
        for tab in ('lich', 'nhap', 'viet', 'da-dang'):
            with self.subTest(tab=tab):
                self.assertEqual(client.get(self.url, {'tab': tab}).status_code, 200)

    def test_buttons_follow_the_role(self):
        tab = {'tab': 'nhap'}
        admin = self.client_for(self.users['admin']).get(self.url, tab).content.decode()
        manager = self.client_for(self.users['manager']).get(self.url, tab).content.decode()
        agent = self.client_for(self.users['agent']).get(self.url, tab).content.decode()
        self.assertIn('value="approve"', admin)
        self.assertIn('value="save"', manager)
        self.assertNotIn('value="approve"', manager)
        self.assertNotIn('value="save"', agent)

    def test_nav_item_only_for_people_with_a_role(self):
        self.assertIn('href="/fanpage/"', self.client_for(self.users['agent']).get(self.url).content.decode())
        body = self.client_for(self.outsider).get(reverse('draft_review'), follow=True).content.decode()
        self.assertNotIn('href="/fanpage/"', body)

    # ---------------------------------------------------------- soạn
    def test_manager_edits_but_cannot_publish_or_cancel(self):
        self.act(self.users['manager'], action='save', post_id=self.draft.pk, message='Mẹo mới', link='')
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.message, 'Mẹo mới')

        with mock.patch('core.fanpage.requests.request') as call:
            self.act(self.users['manager'], action='approve', post_id=self.draft.pk, message='x')
            self.act(self.users['manager'], action='cancel', post_id=self.draft.pk)
        call.assert_not_called()
        self.draft.refresh_from_db()
        self.assertEqual((self.draft.status, self.draft.message), ('draft', 'Mẹo mới'))

    def test_agent_cannot_change_anything(self):
        self.act(self.users['agent'], action='save', post_id=self.draft.pk, message='Hack')
        self.act(self.users['agent'], action='create', message='Bài lạ')
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.message, 'Mẹo cũ')
        self.assertFalse(FanpagePost.objects.filter(kind='custom').exists())

    def test_custom_post_gets_utm_only_for_our_own_site(self):
        self.act(self.users['manager'], action='create', message='Bài mới', link='https://asa.arar.vn/giai-phap/')
        self.act(self.users['manager'], action='create', message='Bài khác', link='https://example.com/a')
        own, other = FanpagePost.objects.filter(kind='custom').order_by('pk')
        self.assertIn(f'utm_content=post-{own.pk}', own.link)
        self.assertEqual(own.source_key, f'custom:{own.pk}')
        self.assertEqual(own.created_by, self.users['manager'])
        self.assertEqual(other.link, 'https://example.com/a')

    def test_empty_message_is_rejected(self):
        self.act(self.users['manager'], action='create', message='   ')
        self.assertFalse(FanpagePost.objects.filter(kind='custom').exists())

    # ---------------------------------------------------------- duyệt
    def _approve(self, **extra):
        data = {'action': 'approve', 'post_id': self.draft.pk, 'message': 'Mẹo đã sửa lúc duyệt', 'link': ''}
        data.update(extra)
        with mock.patch('core.fanpage.requests.get', return_value=fake_response({'access_token': 'page-token'})), \
                mock.patch('core.fanpage.requests.request', return_value=fake_response({'id': '999_9'})) as call:
            self.act(self.users['admin'], **data)
        return call

    def test_admin_approval_saves_edits_then_schedules(self):
        call = self._approve()
        self.assertEqual(call.call_args.kwargs['data']['message'], 'Mẹo đã sửa lúc duyệt')
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, 'scheduled')
        self.assertEqual(self.draft.approved_by, self.users['admin'])

    def test_admin_can_pick_the_time(self):
        when = timezone.localtime(timezone.now() + timedelta(days=3)).replace(hour=9, minute=30, second=0, microsecond=0)
        call = self._approve(scheduled_for=when.strftime('%Y-%m-%dT%H:%M'))
        self.assertEqual(call.call_args.kwargs['data']['scheduled_publish_time'], int(when.timestamp()))

    def test_time_too_soon_is_refused_before_calling_facebook(self):
        soon = timezone.localtime(timezone.now() + timedelta(minutes=5))
        call = self._approve(scheduled_for=soon.strftime('%Y-%m-%dT%H:%M'))
        call.assert_not_called()
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, 'draft')

    def test_calendar_shows_scheduled_post_and_open_slots(self):
        self._approve()
        body = self.client_for(self.users['agent']).get(self.url, {'tab': 'lich'}).content.decode()
        self.assertIn('Mẹo đã sửa lúc duyệt', body)
        self.assertIn('trống', body)

    # ---------------------------------------------------------- đăng ngay
    def _graph(self):
        """GET trả page token rồi permalink; POST/DELETE trả id mới."""
        gets = mock.patch('core.fanpage.requests.get', side_effect=[
            fake_response({'access_token': 'page-token'}),
            fake_response({'permalink_url': 'https://facebook.com/p/9'}),
        ])
        writes = mock.patch('core.fanpage.requests.request', return_value=fake_response({'id': '999_77'}))
        return gets, writes

    def test_admin_publishes_a_draft_now(self):
        gets, writes = self._graph()
        with gets, writes as call:
            self.act(self.users['admin'], action='publish_now', post_id=self.draft.pk, message='Đăng liền', link='')
        method, url = call.call_args.args
        data = call.call_args.kwargs['data']
        self.assertEqual((method, url.endswith('/999/feed')), ('POST', True))
        self.assertNotIn('published', data, 'đăng ngay không được gửi published=false')
        self.assertNotIn('scheduled_publish_time', data)
        self.assertEqual(data['message'], 'Đăng liền')
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, 'published')
        self.assertEqual(self.draft.permalink, 'https://facebook.com/p/9')
        self.assertIsNotNone(self.draft.published_at)

    def test_manager_cannot_publish_now(self):
        with mock.patch('core.fanpage.requests.request') as call:
            self.act(self.users['manager'], action='publish_now', post_id=self.draft.pk)
            self.act(self.users['manager'], action='create_publish', message='Bài lén')
        call.assert_not_called()
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, 'draft')
        self.assertFalse(FanpagePost.objects.filter(kind='custom').exists())

    def test_publishing_a_scheduled_post_removes_the_scheduled_copy_first(self):
        self.draft.status, self.draft.fb_post_id = 'scheduled', '999_old'
        self.draft.scheduled_for = timezone.now() + timedelta(days=1)
        self.draft.save()
        gets, writes = self._graph()
        with gets, writes as call:
            self.act(self.users['admin'], action='publish_now', post_id=self.draft.pk, tab='da-dang')
        calls = [(c.args[0], c.args[1].rsplit('/', 1)[-1]) for c in call.call_args_list]
        self.assertEqual(calls, [('DELETE', '999_old'), ('POST', 'feed')])
        self.draft.refresh_from_db()
        self.assertEqual((self.draft.status, self.draft.fb_post_id, self.draft.scheduled_for), ('published', '999_77', None))

    def test_compose_and_publish_in_one_go(self):
        gets, writes = self._graph()
        with gets, writes:
            self.act(self.users['admin'], action='create_publish', message='Bài viết rồi đăng luôn',
                     link='https://asa.arar.vn/huong-dan/')
        post = FanpagePost.objects.get(kind='custom')
        self.assertEqual(post.status, 'published')
        self.assertIn(f'utm_content=post-{post.pk}', post.link)

    def test_published_post_cannot_be_published_again(self):
        self.draft.status = 'published'
        self.draft.save()
        with mock.patch('core.fanpage.requests.request') as call:
            self.act(self.users['admin'], action='publish_now', post_id=self.draft.pk)
        call.assert_not_called()

    # ---------------------------------------------------------- sau đăng
    def test_published_tab_counts_leads_by_utm(self):
        post = FanpagePost.objects.create(
            kind='article', source_key='article:x', message='Bài', status='published', fb_post_id='999_5',
            published_at=timezone.now(),
            link='https://asa.arar.vn/huong-dan/x/?utm_source=facebook&utm_medium=social&utm_campaign=fanpage&utm_content=x',
        )
        MarketingLead.objects.create(name='A', phone='0912345678', utm_source='facebook', utm_medium='social', utm_content='x')
        MarketingLead.objects.create(name='B', phone='0912345679', utm_source='google', utm_content='x')
        response = self.client_for(self.users['agent']).get(self.url, {'tab': 'da-dang'})
        published = response.context['published']
        self.assertEqual(published[0].pk, post.pk)
        self.assertEqual(published[0].lead_count, 1)

    def test_refresh_stats(self):
        post = FanpagePost.objects.create(kind='tip', source_key='tip:b:1', message='m', status='published', fb_post_id='999_6')
        payload = {'reactions': {'summary': {'total_count': 7}}, 'comments': {'summary': {'total_count': 2}}, 'shares': {'count': 1}}
        with mock.patch('core.fanpage.requests.get', side_effect=[fake_response({'access_token': 't'}), fake_response(payload)]):
            self.act(self.users['manager'], action='stats', post_id=post.pk, tab='da-dang')
        post.refresh_from_db()
        self.assertEqual(post.stats, {'reactions': 7, 'comments': 2, 'shares': 1})
