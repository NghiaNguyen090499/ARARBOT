"""
Kiểm tra trục nội dung hướng dẫn: trang chạy được, Google đọc được, và có chỗ
nhận lead. Bài viết mỏng hoặc mất liên kết nội bộ là hai cách phổ biến nhất
khiến nội dung SEO không mang lại gì.
"""
import json
import re

from django.test import Client, TestCase
from django.urls import reverse

from core.article_pages import (
    _clean_blocks,
    articles,
    get_article,
    industry_links,
    related_articles,
)

MIN_WORDS = 900


def json_ld(body):
    return [json.loads(block) for block in
            re.findall(r'<script type="application/ld\+json">(.*?)</script>', body, re.S)]


class ArticleLoaderTests(TestCase):
    def test_there_is_at_least_one_article(self):
        self.assertTrue(articles(), 'Chưa có bài nào trong core/articles/')

    def test_every_article_has_what_a_search_result_needs(self):
        for article in articles():
            with self.subTest(slug=article['slug']):
                self.assertTrue(article['title'])
                self.assertTrue(article['description'], 'thiếu meta description')
                self.assertTrue(article['slug'])
                self.assertTrue(article['blocks'])

    def test_no_article_is_thin(self):
        """Bài dưới ~900 từ hiếm khi xếp hạng được cho truy vấn có cạnh tranh."""
        for article in articles():
            with self.subTest(slug=article['slug']):
                self.assertGreaterEqual(article['word_count'], MIN_WORDS)

    def test_related_industry_slugs_all_resolve(self):
        """Slug lĩnh vực gõ sai sẽ âm thầm mất liên kết nội bộ."""
        for article in articles():
            with self.subTest(slug=article['slug']):
                self.assertEqual(
                    len(industry_links(article)),
                    len(article['related_industries']),
                    'có slug lĩnh vực không tồn tại',
                )

    def test_unknown_block_types_are_dropped_not_rendered(self):
        blocks = _clean_blocks([
            {'type': 'p', 'text': 'giữ lại'},
            {'type': 'script', 'text': 'bỏ đi'},
            {'type': 'p'},
            'không phải dict',
        ])
        self.assertEqual([b['type'] for b in blocks], ['p', 'p'])

    def test_get_article_handles_missing_and_slashes(self):
        slug = articles()[0]['slug']
        self.assertIsNotNone(get_article(slug))
        self.assertIsNotNone(get_article('/' + slug + '/'))
        self.assertIsNone(get_article('khong-ton-tai'))

    def test_related_articles_never_include_the_current_one(self):
        slug = articles()[0]['slug']
        self.assertNotIn(slug, [a['slug'] for a in related_articles(slug)])


class ArticlePageTests(TestCase):
    def setUp(self):
        self.article = articles()[0]
        self.url = reverse('article_detail', args=[self.article['slug']])

    def test_index_lists_every_article(self):
        body = Client().get(reverse('article_index')).content.decode('utf-8')
        for article in articles():
            self.assertIn(reverse('article_detail', args=[article['slug']]), body)

    def test_detail_renders_the_content(self):
        response = Client().get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.article['title'])

    def test_share_preview_shows_the_article_not_the_site_default(self):
        """Facebook/Zalo dựng thẻ xem trước từ og:*; sai ở đây là link chia sẻ hiện tiêu đề chung."""
        from django.utils.html import escape

        for url, title, description in (
            (self.url, self.article['title'], self.article['description']),
            (reverse('article_index'), 'Hướng dẫn bán hàng qua tin nhắn', None),
        ):
            with self.subTest(url=url):
                body = Client().get(url).content.decode('utf-8')
                self.assertEqual(body.count('<meta name="description"'), 1, 'trùng thẻ description')
                self.assertIn(f'<meta property="og:title" content="{escape(title)}">', body)
                if description:
                    self.assertIn(f'<meta property="og:description" content="{escape(description)}">', body)

    def test_unknown_slug_is_404(self):
        self.assertEqual(Client().get('/huong-dan/khong-ton-tai/').status_code, 404)

    def test_article_carries_a_lead_form(self):
        body = Client().get(self.url).content.decode('utf-8')
        self.assertIn(reverse('submit_lead'), body)

    def test_article_links_back_into_the_industry_pages(self):
        body = Client().get(self.url).content.decode('utf-8')
        for page in industry_links(self.article):
            self.assertIn(reverse('industry_landing', args=[page['url_slug']]), body)

    def test_structured_data_is_valid_and_describes_an_article(self):
        body = Client().get(self.url).content.decode('utf-8')
        graphs = json_ld(body)
        self.assertTrue(graphs, 'không có JSON-LD')
        types = [node.get('@type') for graph in graphs for node in graph.get('@graph', [graph])]
        self.assertIn('Article', types)
        self.assertIn('BreadcrumbList', types)

    def test_faq_schema_matches_the_faq_shown_on_the_page(self):
        """Schema FAQ khai câu không có trên trang là vi phạm hướng dẫn của Google."""
        body = Client().get(self.url).content.decode('utf-8')
        nodes = [node for graph in json_ld(body)
                 for node in graph.get('@graph', [graph])
                 if node.get('@type') == 'FAQPage']
        if not self.article['faqs']:
            self.assertFalse(nodes)
            return
        self.assertEqual(len(nodes[0]['mainEntity']), len(self.article['faqs']))
        for question in nodes[0]['mainEntity']:
            self.assertIn(question['name'], body)

    def test_article_is_indexable(self):
        response = Client().get(self.url)
        self.assertNotIn('X-Robots-Tag', response)


class ArticleSeoSurfaceTests(TestCase):
    def test_sitemap_lists_the_index_and_every_article(self):
        body = Client().get('/sitemap.xml').content.decode('utf-8')
        self.assertIn(reverse('article_index'), body)
        for article in articles():
            self.assertIn(reverse('article_detail', args=[article['slug']]), body)

    def test_sitemap_entries_carry_lastmod(self):
        body = Client().get('/sitemap.xml').content.decode('utf-8')
        block = re.search(
            r'<url><loc>[^<]*%s</loc>(.*?)</url>' % re.escape(reverse('article_index')),
            body, re.S,
        )
        self.assertIsNotNone(block)
        self.assertIn('<lastmod>', block.group(1))

    def test_robots_allows_the_guides(self):
        body = Client().get('/robots.txt').content.decode('utf-8')
        self.assertIn('Allow: /huong-dan/', body)
        self.assertNotIn('Disallow: /huong-dan/', body)

    def test_public_pages_link_to_the_guides(self):
        """Không có liên kết nội bộ thì Google khó tìm ra trục nội dung mới."""
        for path in ['/', reverse('industry_index')]:
            with self.subTest(path=path):
                body = Client().get(path).content.decode('utf-8')
                self.assertIn(reverse('article_index'), body)
