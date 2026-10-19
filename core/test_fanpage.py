"""
Đăng bài Fanpage: soạn nháp, xếp lịch, gọi Facebook.

Mọi lời gọi Graph API đều được giả lập — test không bao giờ đăng thật lên trang.
"""
from datetime import datetime
from unittest import mock
from urllib.parse import parse_qs, urlparse

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core import fanpage
from core.article_pages import articles
from core.models import FanpagePost

PAGE_SETTINGS = dict(
    META_PAGE_ID='999',
    META_PAGE_TOKEN='system-user-token',
    FANPAGE_POST_WEEKDAYS='0,2,4',
    FANPAGE_POST_TIME='20:00',
    SEO_CANONICAL_HOST='https://asa.arar.vn',
)


def vn(year, month, day, hour=0, minute=0):
    return timezone.make_aware(datetime(year, month, day, hour, minute), timezone.get_current_timezone())


def fake_response(payload, status=200):
    response = mock.Mock(status_code=status)
    response.json.return_value = payload
    return response


class DraftTests(TestCase):
    def test_link_carries_utm_for_attribution(self):
        slug = articles()[0]['slug']
        with override_settings(SEO_CANONICAL_HOST='https://asa.arar.vn'):
            link = fanpage.article_link(slug)
        parsed = urlparse(link)
        self.assertEqual(parsed.netloc, 'asa.arar.vn')
        self.assertEqual(parsed.path, f'/huong-dan/{slug}/')
        query = parse_qs(parsed.query)
        self.assertEqual(query['utm_source'], ['facebook'])
        self.assertEqual(query['utm_medium'], ['social'])
        self.assertEqual(query['utm_content'], [slug])

    def test_article_shares_come_first_then_tips(self):
        created = fanpage.create_drafts(limit=len(articles()) + 2)
        kinds = [post.kind for post in created]
        self.assertEqual(kinds[:len(articles())], ['article'] * len(articles()))
        self.assertEqual(kinds[len(articles()):], ['tip', 'tip'])
        for post in created:
            self.assertEqual(post.status, 'draft')
            if post.kind == 'article':
                self.assertTrue(post.link)
            else:
                self.assertEqual(post.link, '')

    def test_drafts_quote_the_article_and_never_repeat(self):
        first = fanpage.create_drafts(limit=3)
        second = fanpage.create_drafts(limit=3)
        keys = [post.source_key for post in first + second]
        self.assertEqual(len(keys), len(set(keys)))
        article = articles()[0]
        share = FanpagePost.objects.get(source_key=f"article:{article['slug']}")
        self.assertIn(article['title'].upper(), share.message)
        self.assertIn(article['lead'], share.message)

    def test_tips_rotate_across_articles(self):
        tips = [post for post in fanpage.create_drafts(limit=50) if post.kind == 'tip']
        first_round = [post.source_key.split(':')[1] for post in tips[:len(articles())]]
        self.assertEqual(len(set(first_round)), len(articles()), 'mẹo đầu tiên phải từ các bài khác nhau')


@override_settings(**PAGE_SETTINGS)
class SlotTests(TestCase):
    def test_next_slot_is_mon_wed_fri_8pm(self):
        tuesday_morning = vn(2026, 10, 20, 9)          # thứ 3
        self.assertEqual(fanpage.next_free_slot(tuesday_morning), vn(2026, 10, 21, 20))

    def test_slot_too_close_is_skipped(self):
        monday_745pm = vn(2026, 10, 19, 19, 45)        # thứ 2, còn 15 phút
        self.assertEqual(fanpage.next_free_slot(monday_745pm), vn(2026, 10, 21, 20))

    def test_taken_slot_is_skipped(self):
        FanpagePost.objects.create(kind='tip', source_key='x', message='m', status='scheduled',
                                   scheduled_for=vn(2026, 10, 21, 20))
        self.assertEqual(fanpage.next_free_slot(vn(2026, 10, 20, 9)), vn(2026, 10, 23, 20))


@override_settings(**PAGE_SETTINGS)
class GraphTests(TestCase):
    def setUp(self):
        self.post = FanpagePost.objects.create(
            kind='article', source_key='article:a', message='Xin chào', link='https://asa.arar.vn/huong-dan/a/?utm_source=facebook',
        )

    def test_schedule_sends_an_unpublished_post_with_the_slot_time(self):
        with mock.patch('core.fanpage.requests.get', return_value=fake_response({'access_token': 'page-token'})) as get, \
                mock.patch('core.fanpage.requests.request', return_value=fake_response({'id': '999_1'})) as post:
            slot = fanpage.schedule(self.post, now=vn(2026, 10, 20, 9))

        self.assertEqual(slot, vn(2026, 10, 21, 20))
        self.assertEqual(get.call_args.kwargs['params']['access_token'], 'system-user-token')
        method, url = post.call_args.args
        data = post.call_args.kwargs['data']
        self.assertEqual(method, 'POST')
        self.assertTrue(url.endswith('/999/feed'))
        self.assertEqual(data['access_token'], 'page-token')
        self.assertEqual(data['published'], 'false')
        self.assertEqual(data['scheduled_publish_time'], int(slot.timestamp()))
        self.assertEqual(data['link'], self.post.link)

        self.post.refresh_from_db()
        self.assertEqual(self.post.status, 'scheduled')
        self.assertEqual(self.post.fb_post_id, '999_1')
        self.assertEqual(self.post.scheduled_for, slot)

    def test_facebook_error_marks_the_post_failed(self):
        error = fake_response({'error': {'message': 'Invalid token'}}, status=400)
        with mock.patch('core.fanpage.requests.get', return_value=fake_response({'access_token': 'page-token'})), \
                mock.patch('core.fanpage.requests.request', return_value=error):
            with self.assertRaises(fanpage.FanpageError):
                fanpage.schedule(self.post, now=vn(2026, 10, 20, 9))
        self.post.refresh_from_db()
        self.assertEqual(self.post.status, 'failed')
        self.assertIn('Invalid token', self.post.error)

    def test_only_drafts_can_be_scheduled(self):
        self.post.status = 'published'
        with self.assertRaises(fanpage.FanpageError):
            fanpage.schedule(self.post)

    def test_cancel_deletes_on_facebook_and_returns_to_draft(self):
        self.post.status, self.post.fb_post_id, self.post.scheduled_for = 'scheduled', '999_1', vn(2026, 10, 21, 20)
        self.post.save()
        with mock.patch('core.fanpage.requests.get', return_value=fake_response({'access_token': 'page-token'})), \
                mock.patch('core.fanpage.requests.request', return_value=fake_response({'success': True})) as call:
            fanpage.cancel(self.post)
        self.assertEqual(call.call_args.args[0], 'DELETE')
        self.assertTrue(call.call_args.args[1].endswith('/999_1'))
        self.post.refresh_from_db()
        self.assertEqual((self.post.status, self.post.fb_post_id, self.post.scheduled_for), ('draft', '', None))

    def test_sync_marks_published(self):
        self.post.status, self.post.fb_post_id, self.post.scheduled_for = 'scheduled', '999_1', vn(2026, 10, 21, 20)
        self.post.save()
        responses = [fake_response({'access_token': 'page-token'}),
                     fake_response({'is_published': True, 'permalink_url': 'https://facebook.com/p/1'})]
        with mock.patch('core.fanpage.requests.get', side_effect=responses):
            self.assertTrue(fanpage.sync(self.post))
        self.post.refresh_from_db()
        self.assertEqual(self.post.status, 'published')
        self.assertEqual(self.post.permalink, 'https://facebook.com/p/1')


@override_settings(**PAGE_SETTINGS)
class AdminTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'pw-12345-xyz')
        self.client = Client()
        self.client.force_login(self.user)

    def test_changelist_and_draft_button(self):
        url = reverse('admin:core_fanpagepost_changelist')
        self.assertEqual(self.client.get(url).status_code, 200)
        response = self.client.post(reverse('admin:core_fanpagepost_create_drafts'))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(FanpagePost.objects.count(), 6)

    def test_draft_button_rejects_get(self):
        self.assertEqual(self.client.get(reverse('admin:core_fanpagepost_create_drafts')).status_code, 405)

    def test_approve_action_schedules_and_records_approver(self):
        post = FanpagePost.objects.create(kind='tip', source_key='tip:a:1', message='Mẹo')
        with mock.patch('core.fanpage.requests.get', return_value=fake_response({'access_token': 'page-token'})), \
                mock.patch('core.fanpage.requests.request', return_value=fake_response({'id': '999_2'})):
            self.client.post(reverse('admin:core_fanpagepost_changelist'), {
                'action': 'approve_and_schedule',
                '_selected_action': [post.pk],
            })
        post.refresh_from_db()
        self.assertEqual(post.status, 'scheduled')
        self.assertEqual(post.approved_by, self.user)

    def test_scheduled_post_is_locked_for_editing(self):
        post = FanpagePost.objects.create(kind='tip', source_key='tip:a:2', message='Mẹo', status='scheduled',
                                          scheduled_for=timezone.now() + timezone.timedelta(days=2))
        body = self.client.get(reverse('admin:core_fanpagepost_change', args=[post.pk])).content.decode()
        self.assertNotIn('name="message"', body)
