"""
Trang báo cáo chia sẻ được: đúng đường dẫn, mở được không cần đăng nhập,
và không bao giờ vào chỉ mục tìm kiếm.
"""
from django.test import Client, TestCase

from core.admin_models import Company


class BaoCaoPageTests(TestCase):
    def setUp(self):
        self.client = Client()

    def test_opens_without_login(self):
        """Người nhận link là người ngoài hệ thống, không có tài khoản."""
        response = self.client.get('/bao_cao_2026_0907')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Hiệu năng trợ lý AI')
        self.assertContains(response, '29/08 – 07/09/2026')

    def test_trailing_slash_works_too(self):
        response = self.client.get('/bao_cao_2026_0907/')
        self.assertEqual(response.status_code, 200)

    def test_never_indexable(self):
        response = self.client.get('/bao_cao_2026_0907')

        self.assertIn('noindex', response['X-Robots-Tag'])
        self.assertIn('nofollow', response['X-Robots-Tag'])
        self.assertContains(response, 'name="robots"')

    def test_robots_txt_disallows_the_prefix(self):
        response = self.client.get('/robots.txt')

        self.assertEqual(response.status_code, 200)
        self.assertIn('Disallow: /bao_cao_', response.content.decode('utf-8'))

    def test_company_slug_route_does_not_swallow_the_report(self):
        """
        core/admin_urls.py bắt `<slug:slug>/` cho dashboard công ty, và
        `bao_cao_2026_0907` là một slug hợp lệ. Route báo cáo phải thắng.
        """
        Company.objects.create(name='Bẫy', code='TRAP', slug='bao_cao_2026_0907')

        response = self.client.get('/bao_cao_2026_0907')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Hiệu năng trợ lý AI')

    def test_carries_no_customer_identifiers(self):
        """
        Trang public thì tuyệt đối không được có dữ liệu định danh khách hàng.
        Chốt lại bằng test để lần sửa báo cáo sau không vô tình thêm vào.
        """
        body = self.client.get('/bao_cao_2026_0907').content.decode('utf-8')

        # Không có số điện thoại 9-11 số kiểu Việt Nam nào ngoài hotline công khai.
        import re
        phones = set(re.findall(r'0\d{9,10}', body))
        self.assertEqual(phones, set(), f'Trang có số điện thoại: {phones}')

    def test_states_how_ai_answers_reached_customers(self):
        body = self.client.get('/bao_cao_2026_0907').content.decode('utf-8')
        self.assertIn('không được gửi cho khách', body)
        self.assertIn('19 câu do AI viết', body)
        self.assertIn('19 câu đã tới khách', body)

    def test_post_is_rejected(self):
        response = self.client.post('/bao_cao_2026_0907')
        self.assertEqual(response.status_code, 405)


class BaoCaoDonGianTests(TestCase):
    """Bản tóm tắt cho người không làm kỹ thuật."""

    URL = '/bao_cao_2026_0907_don_gian'

    def setUp(self):
        self.client = Client()

    def test_opens_without_login(self):
        response = self.client.get(self.URL)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Trợ lý AI giúp được gì cho IRC')

    def test_trailing_slash_works_too(self):
        self.assertEqual(self.client.get(self.URL + '/').status_code, 200)

    def test_never_indexable(self):
        response = self.client.get(self.URL)
        self.assertIn('noindex', response['X-Robots-Tag'])

    def test_states_how_ai_answers_reached_customers(self):
        """
        Điều kiện để đọc đúng báo cáo: gần hết kỳ đo câu AI không được gửi, và
        19 câu tới khách là qua cổng duyệt chứ không phải AI tự gửi. Mất một
        trong hai nửa này là báo cáo sai.
        """
        body = self.client.get(self.URL).content.decode('utf-8')
        self.assertIn('không được gửi cho khách', body)
        self.assertIn('19 câu do AI viết', body)

    def test_keeps_the_weaknesses(self):
        """Bản dễ đọc vẫn phải nêu phần chưa tốt, không chỉ nêu ưu điểm."""
        body = self.client.get(self.URL).content.decode('utf-8')
        self.assertIn('Còn gì chưa ổn?', body)
        self.assertIn('294', body)

    def test_carries_no_customer_identifiers(self):
        import re
        body = self.client.get(self.URL).content.decode('utf-8')
        phones = set(re.findall(r'0\d{9,10}', body))
        self.assertEqual(phones, set(), f'Trang có số điện thoại: {phones}')

    def test_two_reports_link_to_each_other(self):
        simple = self.client.get(self.URL).content.decode('utf-8')
        detailed = self.client.get('/bao_cao_2026_0907').content.decode('utf-8')

        self.assertIn('/bao_cao_2026_0907"', simple)
        self.assertIn('/bao_cao_2026_0907_don_gian', detailed)
