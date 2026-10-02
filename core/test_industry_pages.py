"""
Trang đích theo lĩnh vực sinh từ core/industry_packs/*.json.

Rủi ro chính của loại trang sinh tự động là thành "doorway page": mười URL cùng
một khuôn, chỉ đổi tên ngành. Google hạ hạng loại đó. Nên phần lớn test ở đây
kiểm tra tính *riêng biệt* của từng trang, không chỉ kiểm HTTP 200.
"""
import json
import re

from django.test import Client, TestCase
from django.urls import reverse
from django.utils.html import escape

from .industry_pages import get_landing, landing_pages, related_pages, vi_slug


class IndustrySlugTests(TestCase):
    def test_vietnamese_d_survives_the_slug(self):
        """
        slugify của Django ăn mất chữ đ vì NFKD không tách nó về ASCII:
        "Điện thoại" thành "ien-thoai". URL như thế vừa khó đọc vừa mất từ khoá.
        """
        self.assertEqual(vi_slug('Điện thoại & điện máy'), 'dien-thoai-dien-may')
        self.assertEqual(vi_slug('Bất động sản'), 'bat-dong-san')

    def test_every_pack_gets_a_unique_slug(self):
        slugs = [page['url_slug'] for page in landing_pages()]
        self.assertEqual(len(slugs), len(set(slugs)), f'slug trùng nhau: {slugs}')
        self.assertTrue(all(slugs))

    def test_lookup_and_related(self):
        page = landing_pages()[0]
        self.assertEqual(get_landing(page['url_slug'])['pack_slug'], page['pack_slug'])
        self.assertIsNone(get_landing('khong-ton-tai'))

        others = related_pages(page['url_slug'])
        self.assertEqual(len(others), len(landing_pages()) - 1)
        self.assertNotIn(page['url_slug'], [item['url_slug'] for item in others])


class IndustryLandingTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.pages = landing_pages()

    def test_index_and_every_landing_page_render(self):
        self.assertEqual(self.client.get(reverse('industry_index')).status_code, 200)
        for page in self.pages:
            with self.subTest(page=page['url_slug']):
                response = self.client.get(reverse('industry_landing', args=[page['url_slug']]))
                self.assertEqual(response.status_code, 200)

    def test_unknown_industry_is_404_not_a_blank_page(self):
        self.assertEqual(self.client.get('/giai-phap/khong-ton-tai/').status_code, 404)

    def test_each_page_carries_its_own_title_and_description(self):
        """Trang sinh tự động dễ dùng chung một thẻ meta; đó là nội dung trùng lặp."""
        titles, descriptions = set(), set()
        for page in self.pages:
            body = self.client.get(
                reverse('industry_landing', args=[page['url_slug']])
            ).content.decode('utf-8')
            title = re.search(r'<title>(.*?)</title>', body, re.S).group(1)
            desc = re.search(r'<meta name="description" content="(.*?)">', body, re.S).group(1)
            # Nhãn có dấu & nên trong HTML nó là &amp;.
            self.assertIn(escape(page['label']), title)
            self.assertNotEqual(desc.strip(), '')
            titles.add(title)
            descriptions.add(desc)
        self.assertEqual(len(titles), len(self.pages), 'title bị trùng giữa các trang')
        self.assertEqual(len(descriptions), len(self.pages), 'description bị trùng')

    def test_page_body_shows_the_real_customer_questions(self):
        """
        Nội dung phải là câu khách hỏi thật trong pack — đó là thứ làm trang này
        có giá trị thay vì là khuôn rỗng.
        """
        page = get_landing('y-te-nha-khoa')
        body = self.client.get(
            reverse('industry_landing', args=[page['url_slug']])
        ).content.decode('utf-8')

        self.assertIn('Đặt lịch khám', body)
        first_example = page['intents'][0]['examples'][0]
        self.assertIn(first_example, body)
        # Không để lọt placeholder của persona ra trang công khai.
        self.assertNotIn('{company_name}', body)

    def test_pages_do_not_share_the_same_intent_set(self):
        clinic = get_landing('y-te-nha-khoa')
        bistro = get_landing('nha-hang-fb')
        clinic_keys = {item['key'] for item in clinic['intents']}
        bistro_keys = {item['key'] for item in bistro['intents']}
        self.assertTrue(clinic_keys - bistro_keys)
        self.assertTrue(bistro_keys - clinic_keys)

    def test_structured_data_is_valid_json(self):
        """JSON-LD sinh bằng vòng lặp template rất dễ sai dấu phẩy."""
        for url in [reverse('industry_index')] + [
            reverse('industry_landing', args=[p['url_slug']]) for p in self.pages
        ]:
            body = self.client.get(url).content.decode('utf-8')
            blocks = re.findall(
                r'<script type="application/ld\+json">(.*?)</script>', body, re.S
            )
            self.assertTrue(blocks, f'{url} thiếu JSON-LD')
            for block in blocks:
                with self.subTest(url=url):
                    json.loads(block)

    def test_faq_questions_come_from_the_pack(self):
        page = get_landing('nha-hang-fb')
        body = self.client.get(
            reverse('industry_landing', args=[page['url_slug']])
        ).content.decode('utf-8')
        block = re.search(
            r'<script type="application/ld\+json">(.*?)</script>', body, re.S
        ).group(1)
        graph = json.loads(block)['@graph']
        faq = next(node for node in graph if node['@type'] == 'FAQPage')

        pack_examples = {ex for intent in page['intents'] for ex in intent['examples']}
        self.assertTrue(faq['mainEntity'])
        for entry in faq['mainEntity']:
            self.assertIn(entry['name'], pack_examples)
            self.assertTrue(entry['acceptedAnswer']['text'].strip())

    def test_pages_link_to_each_other(self):
        """Liên kết nội bộ là lý do chính để có trang tổng hợp."""
        body = self.client.get(
            reverse('industry_landing', args=['y-te-nha-khoa'])
        ).content.decode('utf-8')
        for other in related_pages('y-te-nha-khoa'):
            self.assertIn(reverse('industry_landing', args=[other['url_slug']]), body)

    def test_solution_page_links_into_the_industry_pages(self):
        body = self.client.get(reverse('home')).content.decode('utf-8')
        self.assertIn(reverse('industry_index'), body)
        for page in self.pages:
            self.assertIn(reverse('industry_landing', args=[page['url_slug']]), body)


class IndustrySeoSurfaceTests(TestCase):
    def test_sitemap_lists_the_index_and_every_industry(self):
        body = Client().get('/sitemap.xml').content.decode('utf-8')
        self.assertIn(reverse('industry_index'), body)
        for page in landing_pages():
            self.assertIn(reverse('industry_landing', args=[page['url_slug']]), body)

    def test_robots_allows_the_industry_prefix(self):
        body = Client().get('/robots.txt').content.decode('utf-8')
        self.assertIn('Allow: /giai-phap/', body)
        self.assertNotIn('Disallow: /giai-phap/', body)

    def test_industry_pages_are_not_noindexed(self):
        client = Client()
        for url in [reverse('industry_index')] + [
            reverse('industry_landing', args=[p['url_slug']]) for p in landing_pages()
        ]:
            with self.subTest(url=url):
                self.assertNotIn('noindex', client.get(url).get('X-Robots-Tag', ''))

    def test_industry_pages_carry_social_metadata(self):
        body = Client().get(reverse('industry_landing', args=['spa-tham-my'])).content.decode('utf-8')
        self.assertIn('rel="canonical"', body)
        self.assertIn('property="og:title"', body)
        self.assertIn('property="og:image"', body)
        self.assertIn('name="twitter:card"', body)


class IndustryKeywordTests(TestCase):
    """Từ khoá của pack vừa là nội dung SEO, vừa là dữ liệu chấm điểm gợi ý.

    Sửa cho SEO mà làm lệch gợi ý là loại lỗi không ai thấy cho tới khi khách
    chọn nhầm bộ, nên hai vai trò đó phải được kiểm cùng lúc.
    """

    def test_every_pack_declares_keywords(self):
        """Pack không có từ khoá thì dòng 'Phù hợp với' trên trang bị trống."""
        for page in landing_pages():
            with self.subTest(page=page['url_slug']):
                self.assertTrue(page['keywords'], 'pack chưa khai keywords')

    def test_a_business_described_by_its_own_keywords_matches_its_pack(self):
        """Bảo vệ điều thực sự quan trọng: pack đúng phải xếp hạng nhất.

        Từ khoá của pack này có thể nằm lọt trong từ khoá pack khác ("shop" nằm
        trong "shop điện thoại"). Điểm số tính theo số từ nên cụm dài vẫn thắng —
        test này giữ cho tính chất đó không bị phá.
        """
        from core.intent_studio import FALLBACK_SLUG, load_packs, score_packs

        for slug, pack in load_packs().items():
            if slug == FALLBACK_SLUG:
                continue
            specific = [kw for kw in pack['keywords'] if len(kw.split()) > 1]
            if not specific:
                continue
            description = ' '.join(specific[:3])
            with self.subTest(pack=slug):
                ranked = score_packs(description)
                self.assertTrue(ranked, 'không khớp pack nào')
                self.assertEqual(ranked[0]['slug'], slug)

    def test_the_fallback_pack_never_competes_in_scoring(self):
        """Từ khoá của 'dịch vụ tổng quát' thêm cho SEO, không được cướp gợi ý."""
        from core.intent_studio import FALLBACK_SLUG, load_packs, score_packs

        description = ' '.join(load_packs()[FALLBACK_SLUG]['keywords'][:3])
        self.assertNotIn(FALLBACK_SLUG, [item['slug'] for item in score_packs(description)])

    def test_no_pack_is_thin(self):
        """Trang sinh từ pack, nên pack mỏng là trang mỏng."""
        for page in landing_pages():
            with self.subTest(page=page['url_slug']):
                self.assertGreaterEqual(page['intent_count'], 6)
                self.assertGreaterEqual(page['example_count'], 40)

    def test_titles_fit_in_a_search_result(self):
        """Template nối ' · <tên site>', quá dài thì Google cắt mất phần đuôi."""
        for page in landing_pages():
            with self.subTest(page=page['url_slug']):
                full = f"{page['title']} · ARARBOT"
                self.assertLessEqual(len(full), 62, full)
                self.assertGreaterEqual(len(full), 40, full)

    def test_description_covers_the_problem_wording_not_only_the_industry(self):
        """Chỉ nhắm 'chatbot cho ngành X' là bỏ hẳn nhóm tìm theo vấn đề."""
        for page in landing_pages():
            with self.subTest(page=page['url_slug']):
                self.assertIn('quản lý tin nhắn', page['description'])
                self.assertLessEqual(len(page['description']), 320)
