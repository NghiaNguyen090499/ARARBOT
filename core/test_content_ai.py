"""
AI soạn nội dung: chỉ ra nháp, giữ hạn mức tháng, tô số liệu cần kiểm, không đụng llm_health.

OpenRouter luôn được giả lập — test không tốn tiền và không gọi mạng.
"""
import json
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core import content_ai
from core.admin_models import Company, UserRole
from core.models import Article, ContentAIRun, ContentTopic, FanpagePost

LOCMEM_CACHE = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
SETTINGS = dict(
    CACHES=LOCMEM_CACHE,
    OPENROUTER_API_KEY='sk-test',
    PROFILE_EXTRACTION_API_KEY='',
    PROFILE_EXTRACTION_API_URL='https://openrouter.ai/api/v1/chat/completions',
    PROFILE_EXTRACTION_ALLOWED_HOSTS=['openrouter.ai'],
    CONTENT_AI_MODEL='anthropic/claude-sonnet-5.5',
    CONTENT_AI_MONTHLY_BUDGET_USD='10',
    FANPAGE_COMPANY_SLUG='arar',
    SEO_CANONICAL_HOST='https://asa.arar.vn',
)

ARTICLE_JSON = {
    'title': 'Cách trả lời khách hỏi giá qua tin nhắn',
    'keyword': 'trả lời khách hỏi giá',
    'description': 'Cách trả lời khách hỏi giá qua Facebook, Zalo để không mất khách.',
    'lead': 'Trả lời khách hỏi giá thế nào cho khéo.',
    'related_industries': ['thoi-trang-my-pham', 'khong-ton-tai'],
    'blocks': [
        {'type': 'h2', 'text': 'Vì sao khách hỏi giá rồi im'},
        {'type': 'p', 'text': 'Shop tăng 300% đơn sau khi đổi câu trả lời.'},
        {'type': 'script', 'text': '<script>x</script>'},
        {'type': 'faq', 'items': [{'q': 'Có nên báo giá ngay?', 'a': 'Tuỳ.'}]},
    ],
}


def ai_reply(payload, cost=0.05, status=200):
    response = mock.Mock(status_code=status, text='')
    response.json.return_value = {
        'choices': [{'message': {'content': json.dumps(payload, ensure_ascii=False)}}],
        'usage': {'prompt_tokens': 1000, 'completion_tokens': 2000, 'cost': cost},
    } if status == 200 else {'error': {'message': 'Insufficient credits'}}
    return response


def run_now(target, args=(), **kwargs):
    """Chạy luồng nền ngay tại chỗ: thread thật không thấy dữ liệu trong transaction của test."""
    return mock.Mock(start=lambda: target(*args))


@override_settings(**SETTINGS)
class ContentAITests(TestCase):
    def test_article_job_creates_a_draft_never_published(self):
        topic = ContentTopic.objects.create(title='Trả lời khách hỏi giá', keyword='trả lời khách hỏi giá')
        with mock.patch('core.content_ai.requests.post', return_value=ai_reply(ARTICLE_JSON)) as post:
            run = content_ai.start('article', {'topic': topic.title, 'topic_id': topic.pk}, background=False)

        self.assertEqual(run.status, 'done', run.error)
        article = Article.objects.get(pk=run.output['article_id'])
        self.assertEqual(article.status, 'draft')
        self.assertTrue(article.ai_generated)
        self.assertEqual(article.related_industries, ['thoi-trang-my-pham'])
        self.assertNotIn('script', [b['type'] for b in article.blocks])
        topic.refresh_from_db()
        self.assertEqual((topic.status, topic.article), ('drafted', article))
        self.assertEqual(run.cost_usd, Decimal('0.05'))
        sent = post.call_args.kwargs['json']
        self.assertEqual(sent['model'], 'anthropic/claude-sonnet-5.5')
        self.assertIn('KHÔNG được khẳng định', sent['messages'][0]['content'])

    def test_slug_never_collides(self):
        Article.objects.create(slug='cach-tra-loi-khach-hoi-gia-qua-tin-nhan', title='Có rồi')
        with mock.patch('core.content_ai.requests.post', return_value=ai_reply(ARTICLE_JSON)):
            run = content_ai.start('article', {'topic': 'x'}, background=False)
        self.assertEqual(Article.objects.get(pk=run.output['article_id']).slug, 'cach-tra-loi-khach-hoi-gia-qua-tin-nhan-2')

    def test_monthly_budget_is_enforced(self):
        ContentAIRun.objects.create(kind='article', status='done', cost_usd=Decimal('10.01'))
        with mock.patch('core.content_ai.requests.post') as post:
            with self.assertRaises(content_ai.ContentAIError):
                content_ai.start('topics', {}, background=False)
        post.assert_not_called()

    def test_failures_do_not_raise_the_conversation_ai_alarm(self):
        with mock.patch('core.content_ai.requests.post', return_value=ai_reply({}, status=402)), \
                mock.patch('core.llm_health.record_failure') as alarm:
            run = content_ai.start('topics', {}, background=False)
        self.assertEqual(run.status, 'failed')
        self.assertIn('hết số dư', run.error)
        alarm.assert_not_called()

    def test_truncated_reply_is_reported_clearly(self):
        reply = ai_reply({'topics': []})
        reply.json.return_value['choices'][0]['finish_reason'] = 'length'
        with mock.patch('core.content_ai.requests.post', return_value=reply):
            run = content_ai.start('topics', {}, background=False)
        self.assertEqual(run.status, 'failed')
        self.assertIn('bị cắt', run.error)
        self.assertEqual(run.cost_usd, Decimal('0.05'), 'lượt hỏng vẫn tính tiền vào hạn mức')

    def test_claims_are_flagged_for_review(self):
        claims = content_ai.find_claims([
            'Shop tăng 300% đơn sau một tuần.',
            'Chị Lan chủ shop chia sẻ rằng rất hài lòng.',
            'Bạn đang bị đau lưng kéo dài?',
            'Đây là câu bình thường.',
            'Bot không đảm bảo khách sẽ mua.',
            'Chúng tôi cam kết hoàn tiền.',
        ])
        reasons = ' | '.join(c['reason'] for c in claims)
        self.assertIn('Số liệu', reasons)
        self.assertIn('lời khách hàng', reasons)
        self.assertIn('Meta cấm', reasons)
        self.assertIn('Lời hứa', reasons)
        self.assertEqual(len(claims), 4, claims)

    def test_fanpage_job_needs_a_published_article_and_only_drafts(self):
        draft = Article.objects.create(slug='nhap', title='Nháp', status='draft')
        with mock.patch('core.content_ai.requests.post') as post:
            run = content_ai.start('fanpage', {'article_id': draft.pk}, background=False)
        self.assertEqual(run.status, 'failed')
        post.assert_not_called()

        live = Article.objects.create(slug='da-dang', title='Đã đăng', status='published')
        reply = ai_reply({'posts': ['BÀI MỘT\nnội dung', 'BÀI HAI', 'BÀI BA']})
        with mock.patch('core.content_ai.requests.post', return_value=reply):
            run = content_ai.start('fanpage', {'article_id': live.pk}, background=False)
        posts = FanpagePost.objects.filter(pk__in=run.output['post_ids'])
        self.assertEqual(posts.count(), 3)
        for post in posts:
            self.assertEqual(post.status, 'draft')
            self.assertTrue(post.ai_generated)
            self.assertIn('utm_content=da-dang', post.link)

    def test_fanpage_idea_returns_suggestions_only(self):
        reply = ai_reply({'posts': [
            {'angle': 'nỗi đau', 'text': 'KHÁCH NHẮN NỬA ĐÊM\nShop ngủ rồi.'},
            {'angle': 'mẹo nhanh', 'text': 'MẸO: tăng 200% phản hồi'},
            {'angle': 'câu hỏi', 'text': 'BẠN TRẢ LỜI KHÁCH LÚC MẤY GIỜ?'},
        ]})
        with mock.patch('core.content_ai.requests.post', return_value=reply) as post:
            run = content_ai.start('fanpage_idea', {'idea': 'khách nhắn nửa đêm', 'link': ''}, background=False)
        self.assertEqual(run.status, 'done', run.error)
        self.assertEqual(len(run.output['posts']), 3)
        self.assertTrue(run.output['posts'][1]['claims'], 'số liệu 200% phải bị tô')
        self.assertFalse(FanpagePost.objects.exists(), 'gợi ý không được tự tạo bài')
        self.assertIn('không kèm link', post.call_args.kwargs['json']['messages'][1]['content'])

    def test_weekly_command(self):
        ContentTopic.objects.create(title='Chủ đề tuần này')
        Article.objects.create(slug='da-dang', title='Đã đăng', status='published')
        replies = [ai_reply(ARTICLE_JSON), ai_reply({'posts': ['A', 'B', 'C']})]
        out = StringIO()
        with mock.patch('core.content_ai.requests.post', side_effect=replies):
            call_command('content_ai_weekly', stdout=out)
        self.assertTrue(Article.objects.filter(ai_generated=True, status='draft').exists())
        self.assertEqual(FanpagePost.objects.filter(ai_generated=True, status='draft').count(), 3)
        self.assertFalse(Article.objects.filter(ai_generated=True, status='published').exists())

        # Chạy lần hai cùng tuần: không viết lại Fanpage cho cùng bài.
        out = StringIO()
        with mock.patch('core.content_ai.requests.post', return_value=ai_reply({'topics': []})):
            call_command('content_ai_weekly', stdout=out)
        self.assertEqual(FanpagePost.objects.filter(ai_generated=True).count(), 3)


@override_settings(**SETTINGS)
class ContentAIViewTests(TestCase):
    def setUp(self):
        cache.clear()
        User = get_user_model()
        owner = User.objects.create_user('owner@arar.vn', 'owner@arar.vn', 'pw-test-123')
        company = Company.objects.create(name='ARAR', code='ARAR', slug='arar', created_by=owner)
        self.users = {}
        for role in ('manager', 'agent'):
            user = User.objects.create_user(f'{role}@arar.vn', f'{role}@arar.vn', 'pw-test-123')
            UserRole.objects.create(user=user, company=company, role=role, created_by=owner)
            self.users[role] = user

    def client_for(self, role):
        client = Client()
        client.force_login(self.users[role])
        return client

    def post_json(self, role, payload):
        return self.client_for(role).post(reverse('content_ai_start'), json.dumps(payload), content_type='application/json')

    def test_agent_cannot_spend_money(self):
        with mock.patch('core.content_ai.requests.post') as post:
            response = self.post_json('agent', {'kind': 'topics'})
        self.assertEqual(response.status_code, 403)
        post.assert_not_called()

    def test_manager_runs_article_and_status_redirects_to_editor(self):
        with mock.patch('core.content_ai.threading.Thread', side_effect=run_now), \
                mock.patch('core.content_ai.requests.post', return_value=ai_reply(ARTICLE_JSON)):
            data = self.post_json('manager', {'kind': 'article', 'topic': 'Trả lời khách hỏi giá'}).json()
        self.assertTrue(data['ok'], data)
        status = self.client_for('agent').get(data['status_url']).json()
        self.assertEqual(status['status'], 'done')
        article = Article.objects.get(ai_generated=True)
        self.assertEqual(status['redirect'], reverse('article_edit', args=[article.pk]))
        self.assertEqual(article.created_by, self.users['manager'])

    def test_pages_render_with_ai_panels(self):
        article = Article.objects.create(slug='ai-bai', title='Bài AI', ai_generated=True,
                                         blocks=[{'type': 'p', 'text': 'Tăng 50% đơn hàng.'}])
        ContentTopic.objects.create(title='Một chủ đề')
        client = self.client_for('manager')
        listing = client.get(reverse('article_list'), {'view': 'chu-de'})
        self.assertContains(listing, 'Một chủ đề')
        self.assertContains(listing, 'data-ai-kind="topics"')
        editor = client.get(reverse('article_edit', args=[article.pk]))
        self.assertContains(editor, 'cần kiểm chứng')
        self.assertContains(editor, 'data-ai-kind="descriptions"')

    def test_fanpage_write_tab_has_ai_button_for_editors_only(self):
        url = reverse('fanpage')
        self.assertContains(self.client_for('manager').get(url, {'tab': 'viet'}), 'data-ai-kind="fanpage_idea"')
        self.assertNotContains(self.client_for('agent').get(url, {'tab': 'viet'}), 'data-ai-kind="fanpage_idea"')
        with mock.patch('core.content_ai.requests.post') as post:
            response = self.post_json('manager', {'kind': 'fanpage_idea', 'idea': '  '})
        self.assertEqual(response.status_code, 400)
        post.assert_not_called()

    def test_topic_queue_add_and_skip(self):
        client = self.client_for('manager')
        client.post(reverse('content_topic_action'), {'action': 'add', 'title': 'Chủ đề mới'})
        topic = ContentTopic.objects.get()
        client.post(reverse('content_topic_action'), {'action': 'skip', 'topic_id': topic.pk})
        topic.refresh_from_db()
        self.assertEqual(topic.status, 'skipped')
        self.client_for('agent').post(reverse('content_topic_action'), {'action': 'add', 'title': 'Lén'})
        self.assertEqual(ContentTopic.objects.count(), 1)
