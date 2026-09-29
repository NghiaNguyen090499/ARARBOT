"""
Tenant isolation and access control for the Sales module.

This file is the automated form of the A-04 permission matrix in
SALES_REVIEW_PLAN_2026-08-31.md. It exists because the sales views used to
carry only ``@login_required`` while the sales models had no company boundary,
so any authenticated account - including one auto-provisioned its own workspace
by ``core.accounts.ensure_user_workspace`` - could read and edit every
customer and lead in the installation.

Every test here answers one question: can an account see or change data that
does not belong to it?
"""
import json
import uuid

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .admin_models import Company, UserRole
from .sales_models import SalesCustomer, SalesLead

User = get_user_model()


class SalesTenantFixture(TestCase):
    """Two companies with their own staff, plus accounts with no access."""

    @classmethod
    def setUpTestData(cls):
        cls.company_a = Company.objects.create(name='Alpha Retail', code='ALPHA')
        cls.company_b = Company.objects.create(name='Beta Mobile', code='BETA')

        cls.root = User.objects.create_superuser(
            username='root@test', email='root@test', password='pw-root-12345'
        )
        cls.sale_a = cls._member('sale_a@test', cls.company_a, 'agent')
        cls.manager_a = cls._member('manager_a@test', cls.company_a, 'manager')
        cls.viewer_a = cls._member('viewer_a@test', cls.company_a, 'viewer')
        cls.sale_b = cls._member('sale_b@test', cls.company_b, 'agent')
        cls.no_role = User.objects.create_user(
            username='norole@test', email='norole@test', password='pw-norole-12345'
        )

        cls.customer_a = SalesCustomer.objects.create(
            company=cls.company_a, phone='0900000001', name='Khách Alpha'
        )
        cls.customer_b = SalesCustomer.objects.create(
            company=cls.company_b, phone='0900000002', name='Khách Beta'
        )
        cls.lead_a = SalesLead.objects.create(
            company=cls.company_a, customer=cls.customer_a, need_type='inquiry'
        )
        cls.lead_b = SalesLead.objects.create(
            company=cls.company_b, customer=cls.customer_b, need_type='inquiry'
        )

    @staticmethod
    def _member(username, company, role):
        user = User.objects.create_user(
            username=username, email=username, password='pw-member-12345'
        )
        UserRole.objects.create(user=user, company=company, role=role, is_active=True)
        return user

    def client_for(self, user):
        client = Client()
        client.force_login(user)
        return client


class SalesModelCompanyTests(SalesTenantFixture):
    """The save() safety nets must fill company in, never leave data orphaned."""

    def test_lead_inherits_company_from_customer(self):
        lead = SalesLead.objects.create(customer=self.customer_a, need_type='buy')
        self.assertEqual(lead.company_id, self.company_a.id)

    def test_lead_prefers_conversation_company_over_customer(self):
        from .models import Conversation

        conversation = Conversation.objects.create(
            company=self.company_b,
            session_id=f'web:{uuid.uuid4()}',
            channel='web',
            user_id='u-1',
        )
        lead = SalesLead.objects.create(
            customer=self.customer_a, conversation=conversation, need_type='buy'
        )
        self.assertEqual(lead.company_id, self.company_b.id)

    def test_customer_inherits_company_from_its_lead(self):
        orphan = SalesCustomer.objects.create(phone='0900000099', name='Chưa có công ty')
        self.assertIsNone(orphan.company_id)

        SalesLead.objects.create(
            company=self.company_a, customer=orphan, need_type='inquiry'
        )
        orphan.save()
        orphan.refresh_from_db()
        self.assertEqual(orphan.company_id, self.company_a.id)


class SalesPageAccessMatrixTests(SalesTenantFixture):
    """The A-04 matrix: page routes."""

    def test_anonymous_is_redirected_to_login(self):
        for url in (
            reverse('sales_dashboard'),
            reverse('sales_customer_detail', args=[self.customer_a.id]),
            reverse('sales_lead_detail', args=[self.lead_a.id]),
        ):
            with self.subTest(url=url):
                response = Client().get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn('/login/', response['Location'])

    def test_member_sees_own_company_records(self):
        client = self.client_for(self.sale_a)
        self.assertEqual(
            client.get(reverse('sales_customer_detail', args=[self.customer_a.id])).status_code,
            200,
        )
        self.assertEqual(
            client.get(reverse('sales_lead_detail', args=[self.lead_a.id])).status_code,
            200,
        )

    def test_member_cannot_open_another_company_customer(self):
        client = self.client_for(self.sale_a)
        response = client.get(
            reverse('sales_customer_detail', args=[self.customer_b.id])
        )
        self.assertEqual(response.status_code, 404)

    def test_member_cannot_open_another_company_lead(self):
        client = self.client_for(self.sale_a)
        response = client.get(reverse('sales_lead_detail', args=[self.lead_b.id]))
        self.assertEqual(response.status_code, 404)

    def test_dashboard_lists_only_own_company_customers(self):
        client = self.client_for(self.sale_a)
        response = client.get(reverse('sales_dashboard'))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode('utf-8')
        self.assertIn('Khách Alpha', body)
        self.assertNotIn('Khách Beta', body)

    def test_dashboard_totals_count_only_own_company(self):
        client = self.client_for(self.sale_a)
        response = client.get(reverse('sales_dashboard'))
        self.assertEqual(response.context['total_customers'], 1)
        self.assertEqual(response.context['total_leads'], 1)

    def test_export_contains_only_own_company_rows(self):
        """The route is named ``sales_export_csv`` but writes an .xlsx workbook."""
        import io

        from openpyxl import load_workbook

        client = self.client_for(self.sale_a)
        response = client.get(reverse('sales_export_csv'))
        self.assertEqual(response.status_code, 200)

        payload = (
            b''.join(response.streaming_content)
            if getattr(response, 'streaming', False)
            else response.content
        )
        workbook = load_workbook(io.BytesIO(payload), read_only=True)
        values = {
            str(cell)
            for row in workbook.active.iter_rows(values_only=True)
            for cell in row
            if cell is not None
        }
        self.assertIn('0900000001', values)
        self.assertNotIn('0900000002', values)

    def test_missing_uuid_is_404_not_500(self):
        client = self.client_for(self.sale_a)
        response = client.get(reverse('sales_customer_detail', args=[uuid.uuid4()]))
        self.assertEqual(response.status_code, 404)


class SalesApiAccessMatrixTests(SalesTenantFixture):
    """The A-04 matrix: API routes always answer JSON, never HTML."""

    def test_anonymous_api_call_gets_401_json(self):
        response = Client().get(reverse('api_sales_kpi'))
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response['Content-Type'].split(';')[0], 'application/json')
        payload = json.loads(response.content)
        self.assertFalse(payload['ok'])
        self.assertEqual(payload['status'], 401)

    def test_api_404_is_json_not_html(self):
        client = self.client_for(self.sale_a)
        response = client.post(
            reverse('api_lead_change_status', args=[self.lead_b.id]),
            data=json.dumps({'status': 'won'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response['Content-Type'].split(';')[0], 'application/json')

    def test_member_cannot_change_another_company_lead(self):
        client = self.client_for(self.sale_a)
        client.post(
            reverse('api_lead_change_status', args=[self.lead_b.id]),
            data=json.dumps({'status': 'won'}),
            content_type='application/json',
        )
        self.lead_b.refresh_from_db()
        self.assertNotEqual(self.lead_b.status, 'won')

    def test_member_can_change_own_lead(self):
        client = self.client_for(self.sale_a)
        response = client.post(
            reverse('api_lead_change_status', args=[self.lead_a.id]),
            data=json.dumps({'status': 'contacted'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        self.lead_a.refresh_from_db()
        self.assertEqual(self.lead_a.status, 'contacted')

    def test_viewer_cannot_write(self):
        client = self.client_for(self.viewer_a)
        response = client.post(
            reverse('api_lead_change_status', args=[self.lead_a.id]),
            data=json.dumps({'status': 'won'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 403)
        self.lead_a.refresh_from_db()
        self.assertNotEqual(self.lead_a.status, 'won')

    def test_viewer_can_read(self):
        client = self.client_for(self.viewer_a)
        self.assertEqual(client.get(reverse('api_sales_kpi')).status_code, 200)

    def test_kpi_counts_only_own_company(self):
        client = self.client_for(self.sale_a)
        payload = json.loads(client.get(reverse('api_sales_kpi')).content)
        blob = json.dumps(payload)
        self.assertNotIn('Khách Beta', blob)

    def test_customer_update_is_scoped(self):
        client = self.client_for(self.sale_a)
        response = client.post(
            reverse('api_customer_update', args=[self.customer_b.id]),
            data=json.dumps({'name': 'Bị chiếm quyền'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 404)
        self.customer_b.refresh_from_db()
        self.assertEqual(self.customer_b.name, 'Khách Beta')

    def test_create_lead_on_another_company_customer_is_blocked(self):
        client = self.client_for(self.sale_a)
        response = client.post(
            reverse('api_customer_create_lead', args=[self.customer_b.id]),
            data=json.dumps({'need_type': 'buy'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.customer_b.leads.count(), 1)  # only the fixture lead

    def test_created_lead_is_stamped_with_the_caller_company(self):
        client = self.client_for(self.sale_a)
        response = client.post(
            reverse('api_customer_create_lead', args=[self.customer_a.id]),
            data=json.dumps({'need_type': 'buy'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        lead = SalesLead.objects.filter(customer=self.customer_a).order_by('-created_at').first()
        self.assertEqual(lead.company_id, self.company_a.id)


class SalesSuperuserTests(SalesTenantFixture):
    """A superuser without a selected workspace sees everything, by design."""

    def test_root_sees_both_companies(self):
        client = self.client_for(self.root)
        response = client.get(reverse('sales_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_customers'], 2)

    def test_root_can_open_any_customer(self):
        client = self.client_for(self.root)
        for customer in (self.customer_a, self.customer_b):
            with self.subTest(customer=customer.phone):
                response = client.get(
                    reverse('sales_customer_detail', args=[customer.id])
                )
                self.assertEqual(response.status_code, 200)


class SalesImportTests(SalesTenantFixture):
    """CSV import must not overwrite another company's record via a shared phone."""

    def _upload(self, client, csv_text):
        from django.core.files.uploadedfile import SimpleUploadedFile

        upload = SimpleUploadedFile(
            'customers.csv', csv_text.encode('utf-8-sig'), content_type='text/csv'
        )
        return client.post(reverse('sales_import_csv'), {'csv_file': upload})

    def test_import_cannot_hijack_another_company_phone(self):
        client = self.client_for(self.manager_a)
        response = self._upload(
            client, 'SĐT,Họ tên\n0900000002,Đổi tên trái phép\n'
        )
        self.assertEqual(response.status_code, 200)
        self.customer_b.refresh_from_db()
        self.assertEqual(self.customer_b.name, 'Khách Beta')
        self.assertEqual(self.customer_b.company_id, self.company_b.id)

    def test_import_stamps_new_rows_with_the_caller_company(self):
        client = self.client_for(self.manager_a)
        response = self._upload(client, 'SĐT,Họ tên\n0900000123,Khách mới\n')
        self.assertEqual(response.status_code, 200)
        created = SalesCustomer.objects.get(phone='0900000123')
        self.assertEqual(created.company_id, self.company_a.id)

    def test_viewer_cannot_import(self):
        client = self.client_for(self.viewer_a)
        response = self._upload(client, 'SĐT,Họ tên\n0900000456,Khách mới\n')
        self.assertEqual(response.status_code, 403)
        self.assertFalse(SalesCustomer.objects.filter(phone='0900000456').exists())

    def test_viewer_cannot_trigger_gsheet_sync(self):
        client = self.client_for(self.viewer_a)
        response = client.post(reverse('sales_sync_gsheet_master'))
        self.assertEqual(response.status_code, 403)


class NoIndexHeaderTests(SalesTenantFixture):
    """Internal routes must be sealed against indexing; public ones must not be."""

    def test_console_route_sends_noindex(self):
        client = self.client_for(self.sale_a)
        response = client.get(reverse('sales_dashboard'))
        self.assertIn('noindex', response['X-Robots-Tag'])

    def test_login_redirect_also_sends_noindex(self):
        response = Client().get(reverse('sales_dashboard'))
        self.assertIn('noindex', response['X-Robots-Tag'])

    def test_public_landing_is_indexable(self):
        """Trang giới thiệu giờ nằm ở `/` — domain gốc phải có nội dung index được."""
        response = Client().get(reverse('home'))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('X-Robots-Tag', response)

    def test_legacy_solution_url_redirects_permanently_to_root(self):
        """Link cũ, QR và quảng cáo đã in vẫn phải dùng được, và dồn về `/`."""
        response = Client().get('/solution/')
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response['Location'], '/')


class SeoSurfaceTests(TestCase):
    def test_robots_txt_disallows_console_and_points_at_sitemap(self):
        response = Client().get('/robots.txt')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'].split(';')[0], 'text/plain')
        body = response.content.decode('utf-8')
        self.assertIn('Disallow: /sales/', body)
        self.assertIn('Disallow: /api_dashboard/', body)
        self.assertIn('Allow: /giai-phap/', body)
        self.assertIn('/sitemap.xml', body)

    def test_sitemap_lists_public_pages_only(self):
        response = Client().get('/sitemap.xml')
        self.assertEqual(response.status_code, 200)
        body = response.content.decode('utf-8')
        self.assertIn('/giai-phap/', body)
        # /solution/ đã là 301 về `/`: quảng cáo URL chuyển hướng làm loãng tín hiệu.
        self.assertNotIn('/solution/', body)
        self.assertNotIn('/sales/', body)
        self.assertNotIn('/api_dashboard/', body)

    def test_base_template_emits_description_and_canonical(self):
        response = Client().get(reverse('login'))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode('utf-8')
        self.assertIn('<meta name="description"', body)
        self.assertIn('rel="canonical"', body)
        self.assertIn('property="og:title"', body)

    def test_login_is_not_advertised_but_stays_crawlable_for_its_noindex(self):
        """
        Cửa vào console không nằm trong sitemap và được gắn noindex — nhưng
        tuyệt đối không Disallow trong robots.txt: chặn crawl thì crawler không
        đọc được chính thẻ noindex, và URL vẫn có thể lọt vào kết quả tìm kiếm.
        """
        client = Client()
        self.assertNotIn('/login/', client.get('/sitemap.xml').content.decode('utf-8'))
        self.assertNotIn('Disallow: /login/', client.get('/robots.txt').content.decode('utf-8'))

        response = client.get(reverse('login'))
        self.assertIn('noindex', response.get('X-Robots-Tag', ''))

    @override_settings(
        SEO_DEFAULT_OG_IMAGE='svg/logochatbot.jpg',
        SEO_DEFAULT_OG_IMAGE_WIDTH=1500,
        SEO_DEFAULT_OG_IMAGE_HEIGHT=1500,
        SEO_CANONICAL_HOST='https://asa.arar.vn',
    )
    def test_og_image_is_absolute_and_declares_its_real_size(self):
        """
        Facebook/Zalo bỏ qua og:image tương đối mà không báo lỗi, nên đường dẫn
        static phải được ghép thành URL tuyệt đối.
        """
        body = Client().get(reverse('login')).content.decode('utf-8')
        self.assertIn('property="og:image" content="https://asa.arar.vn/static/', body)
        self.assertIn('property="og:image:width" content="1500"', body)
        self.assertIn('property="og:image:height" content="1500"', body)

    @override_settings(
        SEO_DEFAULT_OG_IMAGE='svg/logochatbot.jpg',
        SEO_DEFAULT_OG_IMAGE_WIDTH=1500,
        SEO_DEFAULT_OG_IMAGE_HEIGHT=1500,
    )
    def test_square_image_uses_the_summary_card(self):
        """Ảnh vuông đặt trong khung summary_large_image sẽ bị cắt hai đầu."""
        body = Client().get(reverse('login')).content.decode('utf-8')
        self.assertIn('name="twitter:card" content="summary"', body)

    @override_settings(
        SEO_DEFAULT_OG_IMAGE='svg/banner.png',
        SEO_DEFAULT_OG_IMAGE_WIDTH=1200,
        SEO_DEFAULT_OG_IMAGE_HEIGHT=630,
    )
    def test_wide_image_upgrades_to_the_large_card(self):
        body = Client().get(reverse('login')).content.decode('utf-8')
        self.assertIn('name="twitter:card" content="summary_large_image"', body)

    @override_settings(SEO_DEFAULT_OG_IMAGE='')
    def test_no_image_configured_emits_no_og_image(self):
        body = Client().get(reverse('login')).content.decode('utf-8')
        self.assertNotIn('property="og:image"', body)
        self.assertIn('name="twitter:card" content="summary"', body)

    def test_standalone_legal_pages_carry_social_metadata(self):
        """
        Ba trang pháp lý là HTML độc lập, không extend base.html, nên rất dễ bị
        bỏ sót khi thêm thẻ meta — mà cả ba đều được quảng cáo trong sitemap.
        """
        client = Client()
        for name in ('terms_of_service', 'privacy_policy', 'data_deletion_instructions'):
            with self.subTest(page=name):
                body = client.get(reverse(name)).content.decode('utf-8')
                self.assertIn('<meta name="description"', body)
                self.assertIn('rel="canonical"', body)
                self.assertIn('property="og:title"', body)
                self.assertIn('property="og:image"', body)
                # Nội dung ba trang này bằng tiếng Anh nên locale phải theo nó,
                # không lấy vi_VN của site.
                self.assertIn('property="og:locale" content="en_US"', body)

    def test_no_multiline_short_comment_in_any_template(self):
        """
        Cú pháp {# #} của Django chỉ chạy trên MỘT dòng. Trải nhiều dòng thì cả
        khối bị in nguyên văn ra HTML — và tệ hơn, tag bên trong bị parse thật.
        Comment nhiều dòng phải dùng {% comment %}.
        """
        import re
        from pathlib import Path

        offenders = []
        root = Path(__file__).resolve().parent
        for path in root.rglob('*.html'):
            if 'staticfiles' in path.parts:
                continue
            text = path.read_text(encoding='utf-8', errors='replace')
            for match in re.finditer(r'\{#', text):
                segment = text[match.start():match.start() + 500]
                end = segment.find('#}')
                if end == -1 or '\n' in segment[:end]:
                    line = text[:match.start()].count('\n') + 1
                    offenders.append(f'{path.name}:{line}')
        self.assertEqual(offenders, [], f'comment {{# #}} nhiều dòng: {offenders}')

    def test_no_stray_bytes_before_the_doctype(self):
        """
        BOM ở đầu template bị đẩy ra trước <!DOCTYPE html>, đủ để một số trình
        duyệt rơi vào quirks mode.
        """
        content = Client().get(reverse('login')).content
        self.assertFalse(content.startswith(b'\xef\xbb\xbf'))
        self.assertTrue(content.lstrip().startswith(b'<!DOCTYPE html>'))


class SalesDashboardReadabilityTests(SalesTenantFixture):
    """
    Những gì trang /sales/ phải nói đúng cho người đọc nó cả ngày.

    Mỗi test ở đây tương ứng một chỗ trang cũ nói sai hoặc nói thiếu:

    * Thanh lọc nằm phía trên cả hai tab nhưng "Trạng thái"/"Nhu cầu" chỉ chạm
      tới tab Cơ hội, nên lọc xong nhìn sang tab Khách hàng thấy y nguyên.
    * Tab đang mở chỉ sống trong JavaScript, nên link phân trang của tab Cơ hội
      luôn trả người dùng về tab Khách hàng.
    * Cột "Ý định" in thẳng ``intent_latest`` - trường chỉ webhook Flowise mới
      ghi - nên với hồ sơ do tác vụ trích xuất mở thì cột đó luôn trống.
    """

    def test_status_filter_narrows_the_customer_tab_too(self):
        SalesCustomer.objects.create(
            company=self.company_a, phone='0900000003', name='Khách Không Lead'
        )
        self.lead_a.status = 'negotiation'
        self.lead_a.save(update_fields=['status'])

        response = self.client_for(self.sale_a).get(
            reverse('sales_dashboard'), {'status': 'negotiation'}
        )

        names = [c.name for c in response.context['page_obj']]
        self.assertEqual(names, ['Khách Alpha'])

    def test_filtering_by_status_opens_the_opportunities_tab(self):
        response = self.client_for(self.sale_a).get(
            reverse('sales_dashboard'), {'status': 'new'}
        )
        self.assertEqual(response.context['active_tab'], 'leads')

    def test_the_requested_tab_wins_over_the_default(self):
        response = self.client_for(self.sale_a).get(
            reverse('sales_dashboard'), {'tab': 'customers', 'status': 'new'}
        )
        self.assertEqual(response.context['active_tab'], 'customers')

    def test_an_unknown_tab_value_does_not_leak_into_the_page(self):
        response = self.client_for(self.sale_a).get(
            reverse('sales_dashboard'), {'tab': '"><script>'}
        )
        self.assertEqual(response.context['active_tab'], 'customers')

    def test_customer_need_is_shown_by_its_label_not_its_code(self):
        self.customer_a.need_type_latest = 'hoi_gia'
        self.customer_a.save(update_fields=['need_type_latest'])

        body = self.client_for(self.sale_a).get(
            reverse('sales_dashboard')
        ).content.decode('utf-8')

        self.assertIn('Hỏi giá', body)

    def test_hot_lead_count_is_not_capped_by_the_display_limit(self):
        """
        Thẻ "Lead nóng" từng hiện ``len()`` của danh sách đã cắt còn 8 phần tử,
        nên nó vĩnh viễn không vượt quá 8 dù thực tế có bao nhiêu lead nóng.
        """
        for index in range(10):
            customer = SalesCustomer.objects.create(
                company=self.company_a,
                phone=f'09111000{index:02d}',
                name=f'Khách nóng {index}',
            )
            SalesLead.objects.create(
                company=self.company_a,
                customer=customer,
                need_type='buy_new',
                status='negotiation',
                priority='urgent',
                product_interest_text='Gói phục hồi 10 buổi',
            )

        response = self.client_for(self.sale_a).get(reverse('sales_dashboard'))

        self.assertGreater(response.context['workspace_counts']['hot'], 8)
        self.assertEqual(len(response.context['hot_leads_list']), 8)

    def test_open_leads_badge_comes_from_the_annotation(self):
        """Dùng annotate() thay property để không thêm một COUNT cho mỗi dòng."""
        response = self.client_for(self.sale_a).get(reverse('sales_dashboard'))

        customer = response.context['page_obj'][0]
        self.assertEqual(customer.open_leads_total, 1)

    def test_pagination_links_keep_the_filters_and_the_tab(self):
        for index in range(25):
            customer = SalesCustomer.objects.create(
                company=self.company_a,
                phone=f'09222000{index:02d}',
                name=f'Khách phân trang {index}',
            )
            SalesLead.objects.create(
                company=self.company_a, customer=customer, need_type='inquiry'
            )

        body = self.client_for(self.sale_a).get(
            reverse('sales_dashboard'), {'tab': 'leads', 'need': 'inquiry'}
        ).content.decode('utf-8')

        self.assertIn('need=inquiry', body)
        self.assertIn('tab=leads', body)

    def test_money_is_rendered_in_a_readable_unit(self):
        self.lead_a.status = 'won'
        self.lead_a.deal_value = 1_250_000_000
        self.lead_a.save(update_fields=['status', 'deal_value'])

        body = self.client_for(self.sale_a).get(
            reverse('sales_dashboard')
        ).content.decode('utf-8')

        self.assertIn('1,2 tỷ', body)
        self.assertNotIn('1250000000đ', body)
