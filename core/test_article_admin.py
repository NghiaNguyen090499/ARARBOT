"""
Trang /bai-viet/: chuyển bài sang DB, bảng kiểm SEO, phân quyền soạn ≠ duyệt.
"""
import json

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core import article_seo
from core.admin_models import Company, UserRole
from core.article_pages import articles, get_article, seed_files
from core.models import Article, FanpagePost

LOCMEM_CACHE = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}


IMG_PATH = 'articles/2026/10/' + 'a' * 32 + '.webp'


def long_blocks(words=950):
    """Đủ chữ, đủ H2, có FAQ và ảnh có alt — một bài qua hết bảng kiểm."""
    body = ' '.join(['chữ'] * (words // 3))
    return [
        {'type': 'h2', 'text': 'Phần một'}, {'type': 'p', 'text': body},
        {'type': 'image', 'path': IMG_PATH, 'alt': 'Hộp thư gom tin nhắn', 'caption': ''},
        {'type': 'h2', 'text': 'Phần hai'}, {'type': 'p', 'text': body},
        {'type': 'h2', 'text': 'Phần ba'}, {'type': 'p', 'text': body},
        {'type': 'faq', 'items': [{'q': 'Hỏi một?', 'a': 'Đáp một.'}, {'q': 'Hỏi hai?', 'a': 'Đáp hai.'}]},
    ]


def good_form(**overrides):
    data = {
        'title': 'Chatbot cho tiệm bánh: trả lời khách đặt bánh qua tin nhắn',
        'slug': 'chatbot-tiem-banh',
        'keyword': 'chatbot cho tiệm bánh',
        'description': ('Hướng dẫn dùng chatbot cho tiệm bánh trả lời khách đặt bánh qua Facebook và Zalo: '
                        'hỏi gì trước, khi nào chuyển nhân viên, mẫu câu dùng ngay.'),
        'lead': 'Chatbot cho tiệm bánh giúp trả lời khách đặt bánh lúc đông khách.',
        'related_industries': ['nha-hang-fb'],
        'blocks': json.dumps(long_blocks()),
        'cover_image': '/media/' + IMG_PATH,
        'cover_alt': 'Ảnh bìa',
    }
    data.update(overrides)
    return data


class MigrationAndLoaderTests(TestCase):
    def test_seed_articles_are_in_the_table_and_published(self):
        seeds = {a['slug'] for a in seed_files()}
        self.assertTrue(seeds)
        self.assertEqual(set(Article.objects.filter(status='published').values_list('slug', flat=True)), seeds)

    def test_urls_unchanged_after_moving_to_db(self):
        for slug in (a['slug'] for a in seed_files()):
            with self.subTest(slug=slug):
                self.assertEqual(Client().get(f'/huong-dan/{slug}/').status_code, 200)

    def test_only_published_articles_are_public(self):
        Article.objects.create(slug='nhap-bi-mat', title='Nháp bí mật', status='draft')
        self.assertIsNone(get_article('nhap-bi-mat'))
        self.assertNotIn('nhap-bi-mat', [a['slug'] for a in articles()])
        self.assertEqual(Client().get('/huong-dan/nhap-bi-mat/').status_code, 404)
        self.assertNotIn('nhap-bi-mat', Client().get('/sitemap.xml').content.decode())

    def test_seeded_articles_pass_the_seo_gate(self):
        for obj in Article.objects.all():
            with self.subTest(slug=obj.slug):
                report = article_seo.check({
                    'title': obj.title, 'slug': obj.slug, 'keyword': obj.keyword,
                    'description': obj.description, 'lead': obj.lead,
                    'related_industries': obj.related_industries, 'blocks': obj.blocks,
                }, exclude_pk=obj.pk)
                self.assertTrue(report['can_publish'], report['blocking'])


class SeoCheckTests(TestCase):
    def _check(self, **overrides):
        data = good_form(**overrides)
        data['blocks'] = json.loads(data['blocks'])
        data['cover_image'] = data['cover_image'].replace('/media/', '')
        return article_seo.check(data)

    def _item(self, report, key):
        return next(item for item in report['items'] if item['key'] == key)

    def test_a_good_article_scores_full(self):
        report = self._check()
        self.assertTrue(report['can_publish'])
        self.assertEqual(report['score'], 100, [i for i in report['items'] if i['status'] != 'ok'])

    def test_thin_article_is_blocked(self):
        report = self._check(blocks=json.dumps([{'type': 'p', 'text': 'Ngắn.'}]))
        self.assertFalse(report['can_publish'])
        self.assertTrue(self._item(report, 'words')['blocking'])

    def test_missing_description_and_duplicate_slug_block(self):
        Article.objects.create(slug='chatbot-tiem-banh', title='Bài khác')
        report = self._check(description='')
        self.assertTrue(self._item(report, 'description')['blocking'])
        self.assertTrue(self._item(report, 'slug')['blocking'])

    def test_keyword_placement_is_advice_not_a_block(self):
        report = self._check(keyword='từ khoá không xuất hiện')
        self.assertTrue(report['can_publish'])
        self.assertEqual(self._item(report, 'kw_title')['status'], 'warn')


@override_settings(CACHES=LOCMEM_CACHE, FANPAGE_COMPANY_SLUG='arar', SEO_CANONICAL_HOST='https://asa.arar.vn')
class ArticleViewTests(TestCase):
    def setUp(self):
        cache.clear()
        User = get_user_model()
        owner = User.objects.create_user('owner@arar.vn', 'owner@arar.vn', 'pw-test-123')
        company = Company.objects.create(name='ARAR', code='ARAR', slug='arar', created_by=owner)
        self.users = {}
        for role in ('admin', 'manager', 'agent', 'viewer'):
            user = User.objects.create_user(f'{role}@arar.vn', f'{role}@arar.vn', 'pw-test-123')
            UserRole.objects.create(user=user, company=company, role=role, created_by=owner)
            self.users[role] = user

    def client_for(self, role):
        client = Client()
        client.force_login(self.users[role])
        return client

    def _create(self, role='manager', **overrides):
        self.client_for(role).post(reverse('article_new'), good_form(**overrides))
        return Article.objects.get(slug=overrides.get('slug', 'chatbot-tiem-banh'))

    def test_who_sees_the_pages(self):
        for role in ('admin', 'manager', 'agent'):
            with self.subTest(role=role):
                self.assertEqual(self.client_for(role).get(reverse('article_list')).status_code, 200)
        self.assertEqual(self.client_for('viewer').get(reverse('article_list')).status_code, 403)
        self.assertEqual(self.client_for('agent').get(reverse('article_new')).status_code, 403)

    def test_manager_drafts_and_submits_but_cannot_publish(self):
        obj = self._create()
        self.assertEqual((obj.status, obj.created_by), ('draft', self.users['manager']))
        client = self.client_for('manager')
        client.post(reverse('article_edit', args=[obj.pk]), good_form(action='submit'))
        obj.refresh_from_db()
        self.assertEqual(obj.status, 'review')
        client.post(reverse('article_edit', args=[obj.pk]), good_form(action='publish'))
        obj.refresh_from_db()
        self.assertEqual(obj.status, 'review')
        self.assertEqual(Client().get('/huong-dan/chatbot-tiem-banh/').status_code, 404)

    def test_admin_publishes_and_it_goes_live(self):
        obj = self._create()
        self.client_for('admin').post(reverse('article_edit', args=[obj.pk]), good_form(action='publish'))
        obj.refresh_from_db()
        self.assertEqual(obj.status, 'published')
        self.assertIsNotNone(obj.published_on)
        self.assertEqual(obj.approved_by, self.users['admin'])
        page = Client().get('/huong-dan/chatbot-tiem-banh/')
        self.assertEqual(page.status_code, 200)
        self.assertIn('/huong-dan/chatbot-tiem-banh/', Client().get('/sitemap.xml').content.decode())

    def test_publish_refused_when_seo_gate_fails(self):
        obj = self._create(blocks=json.dumps([{'type': 'p', 'text': 'Quá ngắn.'}]))
        self.client_for('admin').post(reverse('article_edit', args=[obj.pk]),
                                      good_form(action='publish', blocks=json.dumps([{'type': 'p', 'text': 'Quá ngắn.'}])))
        obj.refresh_from_db()
        self.assertEqual(obj.status, 'draft')

    def test_slug_is_locked_once_published(self):
        obj = self._create()
        admin = self.client_for('admin')
        admin.post(reverse('article_edit', args=[obj.pk]), good_form(action='publish'))
        admin.post(reverse('article_edit', args=[obj.pk]), good_form(action='save', slug='doi-slug'))
        obj.refresh_from_db()
        self.assertEqual(obj.slug, 'chatbot-tiem-banh')

    def test_manager_cannot_edit_a_live_article(self):
        obj = self._create()
        self.client_for('admin').post(reverse('article_edit', args=[obj.pk]), good_form(action='publish'))
        self.client_for('manager').post(reverse('article_edit', args=[obj.pk]), good_form(action='save', title='Sửa lén'))
        obj.refresh_from_db()
        self.assertNotEqual(obj.title, 'Sửa lén')

    def test_blocks_are_sanitised(self):
        dirty = json.dumps([
            {'type': 'script', 'text': '<script>alert(1)</script>'},
            {'type': 'p', 'text': '  giữ  '},
            {'type': 'faq', 'items': [{'q': 'Có?', 'a': ''}, {'q': 'Hỏi', 'a': 'Đáp'}]},
            'rác',
        ])
        obj = self._create(blocks=dirty)
        self.assertEqual(obj.blocks, [{'type': 'p', 'text': 'giữ'}, {'type': 'faq', 'items': [{'q': 'Hỏi', 'a': 'Đáp'}]}])

    def test_check_api_and_preview(self):
        obj = self._create()
        client = self.client_for('agent')
        payload = json.loads(good_form()['blocks'])
        response = client.post(reverse('article_check_api'), json.dumps({
            'pk': obj.pk, 'title': 'Ngắn', 'keyword': 'x', 'description': '', 'blocks': payload,
        }), content_type='application/json')
        data = response.json()
        self.assertTrue(data['ok'])
        self.assertFalse(data['can_publish'])

        preview = client.get(reverse('article_preview', args=[obj.pk]))
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview['X-Robots-Tag'], 'noindex, nofollow')
        self.assertContains(preview, 'Bản xem trước')
        self.assertEqual(self.client_for('viewer').get(reverse('article_preview', args=[obj.pk])).status_code, 403)

    def test_share_to_fanpage_creates_one_draft(self):
        obj = self._create()
        self.client_for('admin').post(reverse('article_edit', args=[obj.pk]), good_form(action='publish'))
        for _ in range(2):
            self.client_for('manager').post(reverse('article_edit', args=[obj.pk]), {'action': 'share'})
        posts = FanpagePost.objects.filter(source_key='article:chatbot-tiem-banh')
        self.assertEqual(posts.count(), 1)
        self.assertIn('utm_content=chatbot-tiem-banh', posts.get().link)

    def test_editor_pages_render(self):
        obj = self._create()
        for role in ('admin', 'manager', 'agent'):
            with self.subTest(role=role):
                self.assertEqual(self.client_for(role).get(reverse('article_edit', args=[obj.pk])).status_code, 200)
        self.assertEqual(self.client_for('admin').get(reverse('article_new')).status_code, 200)


def png_bytes(width=2400, height=1200, exif=True):
    import io

    from PIL import Image

    image = Image.new('RGB', (width, height), (17, 68, 115))
    buf = io.BytesIO()
    kwargs = {}
    if exif:
        data = Image.Exif()
        data[0x010F] = 'PhoneMaker'          # Make
        kwargs['exif'] = data.tobytes()
    image.save(buf, 'JPEG', **kwargs)
    return buf.getvalue()


@override_settings(CACHES=LOCMEM_CACHE, FANPAGE_COMPANY_SLUG='arar', SEO_CANONICAL_HOST='https://asa.arar.vn')
class ArticleImageTests(TestCase):
    def setUp(self):
        import tempfile

        cache.clear()
        self.media = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media)
        self.override.enable()
        User = get_user_model()
        owner = User.objects.create_user('owner@arar.vn', 'owner@arar.vn', 'pw-test-123')
        company = Company.objects.create(name='ARAR', code='ARAR', slug='arar', created_by=owner)
        self.users = {}
        for role in ('admin', 'manager', 'agent'):
            user = User.objects.create_user(f'{role}@arar.vn', f'{role}@arar.vn', 'pw-test-123')
            UserRole.objects.create(user=user, company=company, role=role, created_by=owner)
            self.users[role] = user

    def tearDown(self):
        import shutil

        self.override.disable()
        shutil.rmtree(self.media, ignore_errors=True)

    def client_for(self, role):
        client = Client()
        client.force_login(self.users[role])
        return client

    def upload(self, role, content, name='anh.jpg'):
        from django.core.files.uploadedfile import SimpleUploadedFile

        return self.client_for(role).post(reverse('article_image_upload'), {
            'image': SimpleUploadedFile(name, content, content_type='image/jpeg'),
        })

    def test_upload_is_reencoded_resized_and_stripped(self):
        import os

        from PIL import Image

        from core.models import ArticleImage

        response = self.upload('manager', png_bytes())
        data = response.json()
        self.assertTrue(data['ok'], data)
        self.assertRegex(data['path'], r'^articles/\d{4}/\d{2}/[0-9a-f]{32}\.webp$')
        self.assertEqual((data['width'], data['height']), (1600, 800))
        saved = Image.open(os.path.join(self.media, data['path']))
        self.assertEqual(saved.format, 'WEBP')
        self.assertFalse(saved.getexif(), 'EXIF phải bị xoá')
        self.assertEqual(ArticleImage.objects.get().uploaded_by, self.users['manager'])

    def test_fake_image_is_rejected(self):
        response = self.upload('manager', b'<html><script>alert(1)</script></html>', name='x.jpg')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()['ok'])

    def test_agent_cannot_upload(self):
        self.assertEqual(self.upload('agent', png_bytes(200, 100)).status_code, 403)

    def test_foreign_or_bogus_image_urls_are_dropped(self):
        from core.article_admin_views import clean_blocks

        blocks = clean_blocks(json.dumps([
            {'type': 'image', 'src': 'https://evil.example/x.png', 'alt': 'a'},
            {'type': 'image', 'src': 'javascript:alert(1)', 'alt': 'a'},
            {'type': 'image', 'path': '../../etc/passwd', 'alt': 'a'},
            {'type': 'image', 'src': '/media/' + IMG_PATH, 'alt': 'ok'},
        ]))
        self.assertEqual([b['path'] for b in blocks], [IMG_PATH])

    def test_image_without_alt_blocks_publishing(self):
        report = article_seo.check({**good_form(), 'blocks': [
            {'type': 'image', 'path': IMG_PATH, 'alt': ''},
        ] + long_blocks()})
        item = next(i for i in report['items'] if i['key'] == 'img_alt')
        self.assertTrue(item['blocking'])

    def test_published_article_shows_images_and_cover_as_og_image(self):
        path = self.upload('admin', png_bytes(1200, 630)).json()['path']
        blocks = long_blocks()
        blocks[2] = {'type': 'image', 'path': path, 'alt': 'Hộp thư gom tin nhắn', 'caption': 'Chú thích ảnh'}
        admin = self.client_for('admin')
        admin.post(reverse('article_new'), good_form(blocks=json.dumps(blocks), cover_image='/media/' + path))
        obj = Article.objects.get(slug='chatbot-tiem-banh')
        admin.post(reverse('article_edit', args=[obj.pk]),
                   good_form(action='publish', blocks=json.dumps(blocks), cover_image='/media/' + path))
        obj.refresh_from_db()
        self.assertEqual((obj.status, obj.cover_image), ('published', path))

        body = Client().get('/huong-dan/chatbot-tiem-banh/').content.decode()
        self.assertIn(f'src="/media/{path}" alt="Hộp thư gom tin nhắn" width="1200" height="630"', body)
        self.assertIn('Chú thích ảnh', body)
        self.assertIn(f'<meta property="og:image" content="http://testserver/media/{path}">', body)
        self.assertIn('"image": "http://testserver/media/', body)

    def test_robots_allows_article_images_only(self):
        body = Client().get('/robots.txt').content.decode()
        self.assertIn('Disallow: /media/', body)
        self.assertIn('Allow: /media/articles/', body)
