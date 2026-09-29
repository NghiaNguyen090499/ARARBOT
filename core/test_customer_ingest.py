"""
Đường nạp hồ sơ khách: định danh, ranh giới tenant, và trích xuất từ transcript.

File này tồn tại vì ba lỗi đã xảy ra thật trên bản triển khai asa.arar.vn:

* ``SalesCustomer`` được tạo không kèm ``company`` nên ``scope_queryset``
  (fail-closed) lọc sạch — ``/sales/`` hiện "Tổng khách hàng 0" trong khi lead
  của chính khách đó vẫn hiện ra.
* ``SalesCustomer.phone`` unique toàn bảng nên hai công ty cùng chăm một số
  điện thoại dùng chung đúng một hồ sơ, vượt qua mọi lớp lọc theo công ty.
* Khối tạo hồ sơ bị gác sau ``if sales_phone:`` nên hội thoại chưa xin được số
  không để lại dấu vết nào.
"""
import json

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .admin_models import Company, UserRole
from .customer_ingest import (
    apply_profile,
    merge_sales_customers,
    resolve_sales_customer,
)
from .models import Conversation, Customer, Message
from .profile_extraction import extract_with_rules
from .sales_models import SalesCustomer, SalesLead

User = get_user_model()


class IngestFixture(TestCase):
    """Hai công ty, mỗi bên một hội thoại Facebook riêng."""

    @classmethod
    def setUpTestData(cls):
        cls.company_a = Company.objects.create(name='Alpha Clinic', code='ALPHA')
        cls.company_b = Company.objects.create(name='Beta Mobile', code='BETA')
        cls.conv_a = Conversation.objects.create(
            session_id='facebook:aaa111',
            channel='facebook',
            user_id='aaa111',
            company=cls.company_a,
        )
        cls.conv_b = Conversation.objects.create(
            session_id='facebook:bbb222',
            channel='facebook',
            user_id='bbb222',
            company=cls.company_b,
        )


class SalesCustomerIdentityTests(IngestFixture):
    """resolve_sales_customer() là nơi duy nhất quyết định "ai là ai"."""

    def test_new_profile_carries_the_conversation_company(self):
        customer, created = resolve_sales_customer(
            self.conv_a, phone='0912345678', defaults={'name': 'Chị Lan'}
        )

        self.assertTrue(created)
        self.assertEqual(customer.company_id, self.company_a.id)

    def test_same_phone_in_two_companies_stays_two_profiles(self):
        a, _ = resolve_sales_customer(self.conv_a, phone='0912345678')
        b, _ = resolve_sales_customer(self.conv_b, phone='0912345678')

        self.assertNotEqual(a.pk, b.pk)
        self.assertEqual(a.company_id, self.company_a.id)
        self.assertEqual(b.company_id, self.company_b.id)

    def test_second_company_does_not_overwrite_the_first_profile(self):
        a, _ = resolve_sales_customer(
            self.conv_a, phone='0912345678', defaults={'name': 'Khách Alpha'}
        )
        resolve_sales_customer(
            self.conv_b, phone='0912345678', defaults={'name': 'Khách Beta'}
        )

        a.refresh_from_db()
        self.assertEqual(a.name, 'Khách Alpha')

    def test_phone_is_normalised_before_matching(self):
        first, _ = resolve_sales_customer(self.conv_a, phone='0912345678')
        second, created = resolve_sales_customer(self.conv_a, phone='+84 912 345 678')

        self.assertFalse(created)
        self.assertEqual(first.pk, second.pk)

    def test_conversation_without_company_writes_nothing(self):
        orphan = Conversation.objects.create(
            session_id='web:no-company', channel='web', user_id='no-company'
        )

        customer, created = resolve_sales_customer(orphan, phone='0912345678')

        self.assertIsNone(customer)
        self.assertFalse(created)
        self.assertFalse(SalesCustomer.objects.filter(phone='0912345678').exists())


class AnonymousProfileTests(IngestFixture):
    """Khách chưa cho số vẫn phải để lại hồ sơ, rồi gộp lại khi có số."""

    def test_profile_opens_without_a_phone(self):
        customer, created = resolve_sales_customer(self.conv_a, phone='')

        self.assertTrue(created)
        self.assertEqual(customer.phone, '')
        self.assertEqual(customer.social_ids.get('facebook_psid'), 'aaa111')

    def test_two_anonymous_customers_can_coexist_in_one_company(self):
        other = Conversation.objects.create(
            session_id='facebook:ccc333',
            channel='facebook',
            user_id='ccc333',
            company=self.company_a,
        )

        first, _ = resolve_sales_customer(self.conv_a, phone='')
        second, _ = resolve_sales_customer(other, phone='')

        self.assertNotEqual(first.pk, second.pk)

    def test_phone_lands_on_the_anonymous_profile_already_open(self):
        anonymous, _ = resolve_sales_customer(self.conv_a, phone='')

        same, created = resolve_sales_customer(self.conv_a, phone='0912345678')

        self.assertFalse(created)
        self.assertEqual(anonymous.pk, same.pk)
        self.assertEqual(same.phone, '0912345678')

    def test_anonymous_profile_merges_into_the_existing_phone_profile(self):
        known = SalesCustomer.objects.create(
            company=self.company_a, phone='0912345678', name='Chị Lan'
        )
        anonymous, _ = resolve_sales_customer(self.conv_a, phone='')
        lead = SalesLead.objects.create(
            company=self.company_a, customer=anonymous, need_type='inquiry'
        )

        merged, created = resolve_sales_customer(self.conv_a, phone='0912345678')

        self.assertFalse(created)
        self.assertEqual(merged.pk, known.pk)
        self.assertFalse(SalesCustomer.objects.filter(pk=anonymous.pk).exists())
        lead.refresh_from_db()
        self.assertEqual(lead.customer_id, known.pk)
        self.assertEqual(merged.social_ids.get('facebook_psid'), 'aaa111')

    def test_merge_across_companies_is_refused(self):
        a = SalesCustomer.objects.create(company=self.company_a, phone='0900000001')
        b = SalesCustomer.objects.create(company=self.company_b, phone='0900000002')

        with self.assertRaises(ValueError):
            merge_sales_customers(b, a)


class RuleExtractionTests(TestCase):
    """Quy tắc chỉ đọc lời khách, và lấy giá trị mới nhất."""

    def test_phone_is_read_from_customer_messages(self):
        profile = extract_with_rules([
            {'direction': 'in', 'text': 'Chào shop, số em là 09 12 34 56 78 nhé'},
        ])

        self.assertEqual(profile['phone'], '0912345678')

    def test_agent_messages_are_ignored(self):
        profile = extract_with_rules([
            {'direction': 'out', 'text': 'Hotline của trung tâm là 0987654321'},
        ])

        self.assertEqual(profile['phone'], '')

    def test_corrected_phone_wins(self):
        profile = extract_with_rules([
            {'direction': 'in', 'text': 'sđt 0912345678'},
            {'direction': 'in', 'text': 'à nhầm, 0987654321 mới đúng'},
        ])

        self.assertEqual(profile['phone'], '0987654321')

    def test_name_is_read_only_when_stated(self):
        stated = extract_with_rules([
            {'direction': 'in', 'text': 'em tên là Nguyễn Văn An'},
        ])
        unstated = extract_with_rules([
            {'direction': 'in', 'text': 'cho hỏi giá gói phục hồi dây chằng'},
        ])

        self.assertEqual(stated['name'], 'Nguyễn Văn An')
        self.assertEqual(unstated['name'], '')


class ApplyProfileTests(IngestFixture):
    """apply_profile() lấp chỗ trống, không ghi đè."""

    def _profile(self, **overrides):
        base = {
            'name': 'Chị Lan',
            'phone': '0912345678',
            'address': 'Hà Nội',
            'interests': ['Phục hồi dây chằng'],
            'need_text': 'Mổ dây chằng 2 tuần trước, muốn tập phục hồi',
            'intent': 'tu_van',
            'urgency': 'cao',
            'backend': 'rules',
        }
        base.update(overrides)
        return base

    def test_writes_customer_sales_customer_and_lead_in_the_right_company(self):
        customer, sales_customer, lead = apply_profile(self.conv_a, self._profile())

        self.assertEqual(customer.company_id, self.company_a.id)
        self.assertEqual(sales_customer.company_id, self.company_a.id)
        self.assertEqual(lead.company_id, self.company_a.id)
        self.assertEqual(sales_customer.phone, '0912345678')
        self.assertEqual(lead.priority, 'high')

    def test_does_not_overwrite_what_a_human_entered(self):
        apply_profile(self.conv_a, self._profile())
        sales_customer = SalesCustomer.objects.get(phone='0912345678')
        sales_customer.name = 'Tên do sales sửa'
        sales_customer.save(update_fields=['name'])

        apply_profile(self.conv_a, self._profile(name='Tên máy đọc sai'))

        sales_customer.refresh_from_db()
        self.assertEqual(sales_customer.name, 'Tên do sales sửa')

    def test_running_twice_does_not_duplicate_anything(self):
        apply_profile(self.conv_a, self._profile())
        apply_profile(self.conv_a, self._profile())

        self.assertEqual(SalesCustomer.objects.filter(company=self.company_a).count(), 1)
        self.assertEqual(SalesLead.objects.filter(company=self.company_a).count(), 1)
        self.assertEqual(Customer.objects.filter(conversation=self.conv_a).count(), 1)

    def test_no_lead_when_there_is_only_contact_detail(self):
        _, sales_customer, lead = apply_profile(
            self.conv_a,
            self._profile(interests=[], intent='', need_text='', urgency=''),
        )

        self.assertIsNotNone(sales_customer)
        self.assertIsNone(lead)


@override_settings(PROFILE_EXTRACTION_ENABLED=False)
class FlowiseWebhookTenantTests(IngestFixture):
    """Webhook phải gán đúng công ty và không chạm sang tenant khác."""

    def _post(self, payload):
        return self.client.post(
            reverse('flowise_webhook'),
            data=json.dumps(payload),
            content_type='application/json',
        )

    def test_profile_created_by_webhook_has_a_company(self):
        response = self._post({
            'chat_id': self.conv_a.session_id,
            'ten_khach_hang': 'Chị Lan',
            'so_dien_thoai': '0912345678',
            'nhu_cau_khach_hang': 'tu_van',
        })

        self.assertEqual(response.status_code, 200)
        sales_customer = SalesCustomer.objects.get(phone='0912345678')
        self.assertEqual(sales_customer.company_id, self.company_a.id)

    def test_webhook_for_one_company_never_touches_another(self):
        existing = SalesCustomer.objects.create(
            company=self.company_b, phone='0912345678', name='Khách của Beta'
        )

        self._post({
            'chat_id': self.conv_a.session_id,
            'ten_khach_hang': 'Khách của Alpha',
            'so_dien_thoai': '0912345678',
        })

        existing.refresh_from_db()
        self.assertEqual(existing.name, 'Khách của Beta')
        self.assertEqual(
            SalesCustomer.objects.filter(phone='0912345678').count(), 2
        )

    def test_conversation_without_a_phone_still_opens_a_profile(self):
        response = self._post({
            'chat_id': self.conv_a.session_id,
            'ten_khach_hang': 'Khách chưa cho số',
            'nhu_cau_khach_hang': 'tu_van',
        })

        self.assertEqual(response.status_code, 200)
        opened = SalesCustomer.objects.get(company=self.company_a)
        self.assertEqual(opened.phone, '')
        self.assertEqual(opened.social_ids.get('facebook_psid'), 'aaa111')

    def test_unknown_company_is_refused_instead_of_guessed(self):
        response = self._post({
            'chat_id': 'facebook:brand-new-person',
            'so_dien_thoai': '0912345678',
        })

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Company.objects.filter(slug='mobilecity').exists())
        self.assertFalse(SalesCustomer.objects.filter(phone='0912345678').exists())


class MetadataExtractionTests(IngestFixture):
    """
    Metadata của hội thoại là nguồn tên đầy đủ nhất mà trước đó bị bỏ qua.

    Trên asa.arar.vn, 1.914/1.931 hội thoại IRC đã có ``user_name`` từ adapter
    Facebook, nhưng chỉ 2/320 hồ sơ Sales có tên — bộ trích xuất không đọc tới.
    """

    def test_display_name_from_channel_metadata_is_used(self):
        from .profile_extraction import extract_from_metadata

        self.conv_a.metadata = {'user_name': 'Nguyễn Thị Lan', 'page_name': 'IRC'}
        self.conv_a.save(update_fields=['metadata'])

        profile = extract_from_metadata(self.conv_a)

        self.assertEqual(profile['name'], 'Nguyễn Thị Lan')

    def test_phone_in_metadata_is_normalised(self):
        from .profile_extraction import extract_from_metadata

        self.conv_a.metadata = {'customer_phone': '+84 912 345 678'}
        self.conv_a.save(update_fields=['metadata'])

        self.assertEqual(extract_from_metadata(self.conv_a)['phone'], '0912345678')

    def test_name_stated_by_the_customer_beats_the_facebook_display_name(self):
        from .profile_extraction import extract_profile

        self.conv_a.metadata = {'user_name': 'Lan Nguyen'}
        self.conv_a.save(update_fields=['metadata'])
        Message.objects.create(
            session_id=self.conv_a.session_id,
            direction='in',
            text='em tên là Nguyễn Thị Lan ạ',
        )

        self.assertEqual(extract_profile(self.conv_a)['name'], 'Nguyễn Thị Lan')

    def test_metadata_fills_the_name_when_nobody_stated_one(self):
        from .profile_extraction import extract_profile

        self.conv_a.metadata = {'user_name': 'Lan Nguyen'}
        self.conv_a.save(update_fields=['metadata'])
        Message.objects.create(
            session_id=self.conv_a.session_id,
            direction='in',
            text='cho em hỏi giá gói phục hồi dây chằng',
        )

        self.assertEqual(extract_profile(self.conv_a)['name'], 'Lan Nguyen')

    def test_conversation_with_metadata_but_no_messages_still_yields_a_profile(self):
        from .profile_extraction import extract_profile

        self.conv_a.metadata = {'user_name': 'Lan Nguyen', 'phone': '0912345678'}
        self.conv_a.save(update_fields=['metadata'])

        profile = extract_profile(self.conv_a)

        self.assertIsNotNone(profile)
        self.assertEqual(profile['name'], 'Lan Nguyen')
        self.assertEqual(profile['phone'], '0912345678')


class IndustryProfileFieldTests(TestCase):
    """
    Bộ trường hồ sơ phải nói tiếng của ngành đang dùng.

    Trang chi tiết được viết cho một cửa hàng điện thoại; với cơ sở y tế thì
    "Cấu hình mong muốn", "Dung lượng mong muốn" và bảng giá theo ROM vừa vô
    nghĩa vừa luôn rỗng.
    """

    def setUp(self):
        from .sales_profile_fields import profile_fields, vocabulary_for

        self.profile_fields = profile_fields
        self.vocabulary_for = vocabulary_for
        self.clinic = Company.objects.create(
            name='Phòng khám IRC', code='IRC2', industry='healthcare'
        )
        self.shop = Company.objects.create(
            name='Điện thoại Việt', code='DTV2', industry='mobile_retail'
        )

    def _labels(self, company):
        customer = SalesCustomer.objects.create(company=company, phone='0900000001')
        vocab = self.vocabulary_for(company)
        return [f['label'] for f in self.profile_fields(customer, vocab)], vocab

    def test_clinic_does_not_show_device_fields(self):
        labels, vocab = self._labels(self.clinic)

        self.assertIn('Dịch vụ quan tâm', labels)
        self.assertIn('Cơ sở ưa thích', labels)
        self.assertNotIn('Dung lượng mong muốn', labels)
        self.assertFalse(vocab['show_device_specs'])

    def test_phone_shop_keeps_device_fields(self):
        labels, vocab = self._labels(self.shop)

        self.assertIn('SP quan tâm mới nhất', labels)
        self.assertIn('Cửa hàng ưa thích', labels)
        self.assertIn('Dung lượng mong muốn', labels)
        self.assertTrue(vocab['show_device_specs'])

    def test_company_without_an_industry_gets_neutral_wording(self):
        plain = Company.objects.create(name='Chưa đặt ngành', code='PLAIN')

        labels, vocab = self._labels(plain)

        self.assertIn('Quan tâm mới nhất', labels)
        self.assertFalse(vocab['show_device_specs'])

    def test_budget_is_one_field_instead_of_two_empty_ones(self):
        customer = SalesCustomer.objects.create(
            company=self.clinic, phone='0900000002',
            budget_min=2_000_000, budget_max=5_000_000,
        )

        fields = {
            f['label']: f['value']
            for f in self.profile_fields(customer, self.vocabulary_for(self.clinic))
        }

        self.assertEqual(fields['Ngân sách'], '2.000.000đ – 5.000.000đ')

    def test_empty_fields_are_flagged_so_the_page_can_fold_them(self):
        customer = SalesCustomer.objects.create(
            company=self.clinic, phone='0900000003', name='Chị Lan'
        )

        fields = self.profile_fields(customer, self.vocabulary_for(self.clinic))
        empty = [f['label'] for f in fields if f['empty']]

        self.assertNotIn('Họ tên', empty)
        self.assertNotIn('Số điện thoại', empty)
        self.assertIn('Email', empty)


class CustomerDetailPageTests(IngestFixture):
    """Trang chi tiết phải đổi giọng theo ngành, không chỉ đổi dữ liệu."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.company_a.industry = 'healthcare'
        cls.company_a.save(update_fields=['industry'])
        cls.staff = User.objects.create_user(
            username='clinic@test', email='clinic@test', password='pw-clinic-12345'
        )
        UserRole.objects.create(user=cls.staff, company=cls.company_a, role='manager')
        cls.customer = SalesCustomer.objects.create(
            company=cls.company_a, phone='0912345678', name='Chị Lan'
        )

    def test_clinic_page_drops_the_phone_shop_vocabulary(self):
        client = Client()
        client.force_login(self.staff)

        response = client.get(
            reverse('sales_customer_detail', args=[self.customer.id])
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Dịch vụ quan tâm')
        self.assertContains(response, 'Cơ sở ưa thích')
        self.assertNotContains(response, 'Dung lượng mong muốn')
        self.assertNotContains(response, 'Tra cứu giá tham khảo')

    def test_page_reports_how_many_fields_are_filled(self):
        client = Client()
        client.force_login(self.staff)

        response = client.get(
            reverse('sales_customer_detail', args=[self.customer.id])
        )

        self.assertContains(response, 'trường đã có dữ liệu')
        self.assertContains(response, 'trường còn trống')


class ListPageWordingTests(IngestFixture):
    """Trang danh sách không được để lộ mã nội bộ hay trỏ sai dữ liệu."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.company_a.industry = 'healthcare'
        cls.company_a.save(update_fields=['industry'])
        cls.staff = User.objects.create_user(
            username='list@test', email='list@test', password='pw-list-123456'
        )
        UserRole.objects.create(user=cls.staff, company=cls.company_a, role='manager')

    def _client(self):
        client = Client()
        client.force_login(self.staff)
        return client

    def test_internal_source_code_is_not_shown_raw(self):
        Customer.objects.create(
            company=self.company_a,
            conversation=self.conv_a,
            name='Chị Lan',
            source='transcript_extraction',
        )

        response = self._client().get(reverse('customer_list'))

        self.assertContains(response, 'Đọc từ hội thoại')
        # Mã vẫn được phép nằm trong value= của bộ lọc, nhưng không được hiện
        # ra thành chữ cho người đọc.
        self.assertNotContains(response, '>transcript_extraction<')

    def test_address_column_shows_the_address_not_the_branch(self):
        Customer.objects.create(
            company=self.company_a,
            conversation=self.conv_a,
            name='Chị Lan',
            address='12 Láng Hạ, Hà Nội',
            store='chi-nhanh-1',
        )

        response = self._client().get(reverse('customer_list'))

        self.assertContains(response, '12 Láng Hạ, Hà Nội')

    def test_google_sheet_button_is_hidden_when_not_configured(self):
        """
        Nút này từng rơi về một spreadsheet cứng của bản triển khai gốc, nên
        trên tenant khác nó mở đúng bảng tính của công ty khác.
        """
        response = self._client().get(reverse('sales_dashboard'))

        self.assertNotContains(response, 'Google Sheet Master')
        self.assertNotContains(response, 'docs.google.com/spreadsheets')

    @override_settings(GSHEET_SPREADSHEET_URL='https://docs.google.com/spreadsheets/d/abc/edit')
    def test_google_sheet_button_appears_once_configured(self):
        response = self._client().get(reverse('sales_dashboard'))

        self.assertContains(response, 'Google Sheet Master')

    def test_need_has_its_own_column_instead_of_a_grey_sub_line(self):
        """
        Nhu cầu là lý do khách nhắn tới. Khi nó là dòng phụ dưới tên và bị cắt
        còn 40 ký tự, chế độ thẻ dưới 1280px giấu luôn - đúng những màn hình
        sales dùng nhiều nhất.
        """
        Customer.objects.create(
            company=self.company_a,
            conversation=self.conv_a,
            name='Chị Lan',
            needs_latest='Nhà mình bị gãy hở mắt cá ngoài, đã phẫu thuật xuyên kim, giờ muốn hỏi gói phục hồi',
        )

        response = self._client().get(reverse('customer_list'))

        self.assertContains(response, 'data-label="Nhu cầu"')
        self.assertContains(response, 'gãy hở mắt cá ngoài')

    def test_the_product_filter_has_an_input_of_its_own(self):
        """Bộ lọc theo sản phẩm có sẵn trong view nhưng chưa từng có ô nhập nào."""
        response = self._client().get(reverse('customer_list'))

        self.assertContains(response, 'name="product"')

    def test_pagination_keeps_the_product_filter(self):
        for index in range(25):
            conversation = Conversation.objects.create(
                session_id=f'fb_page_{index}',
                channel='facebook',
                user_id=f'psid_page_{index}',
                company=self.company_a,
            )
            Customer.objects.create(
                company=self.company_a,
                conversation=conversation,
                name=f'Khách {index}',
            )

        response = self._client().get(reverse('customer_list'), {'q': 'Khách'})

        self.assertContains(response, 'q=Kh')
        self.assertContains(response, 'page=2')

    def test_chat_id_is_replaced_by_a_link_to_the_conversation(self):
        """"Chat ID: 8f3a…" không ai tra bằng mắt; mở hội thoại thì có."""
        Customer.objects.create(
            company=self.company_a,
            conversation=self.conv_a,
            name='Chị Lan',
            chat_id=self.conv_a.session_id,
        )

        response = self._client().get(reverse('customer_list'))

        self.assertNotContains(response, 'Chat ID:')
        self.assertContains(response, reverse('conversation_detail', args=[self.conv_a.session_id]))


class NeedExtractionTests(TestCase):
    """
    Nhu cầu khách phải đọc được mà không cần gọi mô hình.

    KPI trên asa.arar.vn cho thấy bot đã hỏi nhu cầu 500 lần nhưng không có
    một sự kiện need_collected nào: câu trả lời của khách chưa từng được ghi
    lại ở đâu. Trên kênh tư vấn inbound, tin nhắn *đầu tiên* gần như luôn
    chính là nhu cầu.
    """

    def _need(self, *texts):
        from .profile_extraction import extract_with_rules

        messages = [{'direction': 'in', 'text': t} for t in texts]
        return extract_with_rules(messages)

    def test_opening_message_is_taken_as_the_need(self):
        profile = self._need('Giá dịch vụ phục hồi chấn thương thể thao là bao nhiêu?')

        self.assertEqual(
            profile['need_text'],
            'Giá dịch vụ phục hồi chấn thương thể thao là bao nhiêu?',
        )
        self.assertEqual(profile['intent'], 'hoi_gia')

    def test_greetings_and_attachments_are_skipped(self):
        profile = self._need('hi', '[Attachment]', 'ok ạ', 'Tôi muốn đăng ký lịch hẹn khám')

        self.assertEqual(profile['need_text'], 'Tôi muốn đăng ký lịch hẹn khám')
        self.assertEqual(profile['intent'], 'dat_lich')

    def test_a_bare_phone_number_is_not_a_need(self):
        profile = self._need('0912345678', 'Bác sĩ có điều trị đứt dây chằng không ạ')

        self.assertEqual(profile['phone'], '0912345678')
        self.assertEqual(
            profile['need_text'], 'Bác sĩ có điều trị đứt dây chằng không ạ'
        )

    def test_agent_messages_never_become_the_need(self):
        from .profile_extraction import extract_with_rules

        profile = extract_with_rules([
            {'direction': 'out', 'text': 'Dạ trung tâm có gói phục hồi 10 buổi ạ'},
            {'direction': 'in', 'text': 'Em bị đau gối sau khi chạy bộ'},
        ])

        self.assertEqual(profile['need_text'], 'Em bị đau gối sau khi chạy bộ')

    def test_a_described_condition_falls_back_to_consultation(self):
        """Câu mô tả tình trạng không trúng từ khoá nào vẫn là xin tư vấn."""
        profile = self._need('nhà mình bị gãy hở mắt cá ngoài, đã phẫu thuật xuyên kim')

        self.assertEqual(profile['intent'], 'tu_van')

    def test_nothing_readable_leaves_the_need_empty(self):
        profile = self._need('ok', 'dạ', '[Attachment]')

        self.assertEqual(profile['need_text'], '')
        self.assertEqual(profile['intent'], '')


class ContactCreationPolicyTests(IngestFixture):
    """Khách chưa cho số thì chưa đẩy vào bảng Sales, nhưng vẫn có hồ sơ hội thoại."""

    def _profile(self, phone=''):
        return {
            'name': 'Khách Facebook', 'phone': phone, 'address': '',
            'interests': [], 'need_text': 'Hỏi giá gói phục hồi',
            'intent': 'hoi_gia', 'urgency': '', 'backend': 'rules',
        }

    def test_no_phone_writes_the_conversation_profile_only(self):
        customer, sales_customer, lead = apply_profile(self.conv_a, self._profile())

        self.assertIsNotNone(customer)
        self.assertIsNone(sales_customer)
        self.assertIsNone(lead)
        self.assertFalse(SalesCustomer.objects.filter(company=self.company_a).exists())

    def test_no_phone_still_updates_a_profile_that_already_exists(self):
        existing, _ = resolve_sales_customer(self.conv_a, phone='')

        _, sales_customer, _ = apply_profile(self.conv_a, self._profile())

        self.assertEqual(sales_customer.pk, existing.pk)
        self.assertEqual(sales_customer.name, 'Khách Facebook')

    def test_create_contacts_opens_the_sales_profile_anyway(self):
        _, sales_customer, lead = apply_profile(
            self.conv_a, self._profile(), create_contacts=True
        )

        self.assertIsNotNone(sales_customer)
        self.assertEqual(sales_customer.phone, '')
        self.assertIsNotNone(lead)

    def test_a_phone_always_opens_the_sales_profile(self):
        _, sales_customer, lead = apply_profile(self.conv_a, self._profile('0912345678'))

        self.assertEqual(sales_customer.phone, '0912345678')
        self.assertEqual(sales_customer.need_type_latest, 'hoi_gia')
        self.assertEqual(lead.customer_need_detail, 'Hỏi giá gói phục hồi')


class PlaceholderNameTests(TestCase):
    """Tên chỗ trống của kênh không được lưu thành họ tên khách."""

    def _name(self, raw):
        from core.models import Conversation
        from .profile_extraction import extract_from_metadata

        conv = Conversation(session_id='facebook:x', channel='facebook', user_id='x')
        conv.metadata = {'user_name': raw}
        return extract_from_metadata(conv)['name']

    def test_facebook_placeholder_is_rejected(self):
        self.assertEqual(self._name('Người dùng Facebook'), '')
        self.assertEqual(self._name('Messenger for Business'), '')

    def test_a_real_name_is_kept(self):
        self.assertEqual(self._name('Nguyễn Thị Lan'), 'Nguyễn Thị Lan')


class ExtractionBackendTests(TestCase):
    """
    Chọn backend và thứ tự ưu tiên giữa quy tắc và mô hình.

    Hai lỗi thật mà nhóm test này khoá lại:

    * Backend mặc định là ``rules``, nên bản triển khai đã có khoá vẫn chạy bằng
      bảng từ khoá mà không ai biết.
    * Khi bật mô hình, kết quả được chồng bằng ``_layer()`` - vốn chỉ lấp ô
      trống. Quy tắc luôn đoán sẵn một ``intent``, nên phán đoán của mô hình
      **không bao giờ** được dùng tới.
    """

    def test_auto_falls_back_to_rules_without_any_key(self):
        from .profile_extraction import resolve_backend

        with override_settings(
            PROFILE_EXTRACTION_BACKEND='auto',
            PROFILE_EXTRACTION_API_KEY='',
            OPENROUTER_API_KEY='',
            ANTHROPIC_API_KEY='',
        ):
            self.assertEqual(resolve_backend(), 'rules')

    def test_auto_prefers_the_openai_compatible_endpoint(self):
        """
        Việc này chạy cho *mọi* hội thoại, nên giá mỗi lượt quyết định chứ không
        phải chất lượng suy luận. Có cả hai khoá thì chọn đường rẻ.
        """
        from .profile_extraction import resolve_backend

        with override_settings(
            PROFILE_EXTRACTION_BACKEND='auto',
            PROFILE_EXTRACTION_API_KEY='',
            OPENROUTER_API_KEY='sk-or-test',
            ANTHROPIC_API_KEY='sk-ant-test',
        ):
            self.assertEqual(resolve_backend(), 'openai')

    def test_auto_reuses_the_openrouter_key_already_in_the_deployment(self):
        """Khoá đọc ảnh và khoá đọc hồ sơ là cùng một khoá; đừng bắt dán hai lần."""
        from .profile_extraction import openai_api_key

        with override_settings(PROFILE_EXTRACTION_API_KEY='', OPENROUTER_API_KEY='sk-or-test'):
            self.assertEqual(openai_api_key(), 'sk-or-test')

        with override_settings(PROFILE_EXTRACTION_API_KEY='sk-own', OPENROUTER_API_KEY='sk-or-test'):
            self.assertEqual(openai_api_key(), 'sk-own')

    def test_rules_stays_offline_even_with_a_key(self):
        from .profile_extraction import resolve_backend

        with override_settings(
            PROFILE_EXTRACTION_BACKEND='rules',
            OPENROUTER_API_KEY='sk-or-test',
            ANTHROPIC_API_KEY='sk-ant-test',
        ):
            self.assertEqual(resolve_backend(), 'rules')

    def test_effort_is_only_sent_to_models_that_accept_it(self):
        """Haiku 4.5 trả 400 nếu nhận output_config.effort."""
        from .profile_extraction import _supports_effort

        self.assertFalse(_supports_effort('claude-haiku-4-5'))
        self.assertTrue(_supports_effort('claude-opus-5'))
        self.assertTrue(_supports_effort('claude-sonnet-5'))

    def _conversation(self, session_id, *texts):
        conversation = Conversation.objects.create(
            session_id=session_id, channel='facebook', user_id='psid_' + session_id,
        )
        for text in texts:
            Message.objects.create(
                session_id=conversation.session_id, direction='in', text=text,
            )
        return conversation

    def test_model_overrides_the_keyword_guess(self):
        from unittest.mock import patch

        from . import profile_extraction

        conversation = self._conversation(
            'x1', 'Bên mình có nhận tháo lắp lại cái máy cũ này không ạ',
        )

        model_reply = profile_extraction.empty_profile()
        model_reply.update({
            'backend': 'openai',
            'intent': 'sua_chua',
            'need_text': 'Khách hỏi dịch vụ tháo lắp lại thiết bị cũ',
            'interests': ['tháo lắp thiết bị'],
        })

        with override_settings(PROFILE_EXTRACTION_BACKEND='openai', OPENROUTER_API_KEY='sk-or-test'):
            with patch.object(profile_extraction, 'extract_with_openai', return_value=model_reply):
                profile = profile_extraction.extract_profile(conversation)

        # Bảng từ khoá không có chữ nào khớp câu này nên nó rơi về 'tu_van'.
        self.assertEqual(profile['intent'], 'sua_chua')
        self.assertEqual(profile['need_text'], 'Khách hỏi dịch vụ tháo lắp lại thiết bị cũ')
        self.assertIn('tháo lắp thiết bị', profile['interests'])
        self.assertEqual(profile['backend'], 'rules+openai')

    def test_the_model_never_overwrites_a_phone_the_rules_read(self):
        """SĐT khớp nguyên văn vẫn thắng: mô hình có thể đọc nhầm số cửa hàng."""
        from unittest.mock import patch

        from . import profile_extraction

        conversation = self._conversation('x2', 'Số em là 0912345678, tư vấn giúp em gói phục hồi')

        model_reply = profile_extraction.empty_profile()
        model_reply.update({'backend': 'openai', 'phone': '0900000000'})

        with override_settings(PROFILE_EXTRACTION_BACKEND='openai', OPENROUTER_API_KEY='sk-or-test'):
            with patch.object(profile_extraction, 'extract_with_openai', return_value=model_reply):
                profile = profile_extraction.extract_profile(conversation)

        self.assertEqual(profile['phone'], '0912345678')


class ExtractionCostGuardTests(TestCase):
    """
    Ba van đứng trước mỗi lượt gọi. Trên hàng đợi chạy cho *mọi* hội thoại,
    đây là phần quyết định hoá đơn cuối tháng.
    """

    def test_a_conversation_with_nothing_to_read_is_not_sent_to_the_model(self):
        """"alo shop" + một tấm ảnh + một số điện thoại: mô hình không thêm được gì."""
        from unittest.mock import patch

        from . import profile_extraction

        conversation = Conversation.objects.create(
            session_id='cheap_1', channel='facebook', user_id='psid_cheap_1',
        )
        for text in ('alo', '[Attachment]', '0912345678', 'ok ạ'):
            Message.objects.create(
                session_id=conversation.session_id, direction='in', text=text,
            )

        with override_settings(PROFILE_EXTRACTION_BACKEND='openai', OPENROUTER_API_KEY='sk-or-test'):
            with patch.object(profile_extraction, 'extract_with_openai') as call:
                profile_extraction.extract_profile(conversation)

        call.assert_not_called()

    def test_one_real_question_is_enough_to_pay_for_a_call(self):
        from unittest.mock import patch

        from . import profile_extraction

        conversation = Conversation.objects.create(
            session_id='cheap_2', channel='facebook', user_id='psid_cheap_2',
        )
        for text in ('alo', 'Trung tâm có điều trị đứt dây chằng chéo trước không ạ'):
            Message.objects.create(
                session_id=conversation.session_id, direction='in', text=text,
            )

        with override_settings(PROFILE_EXTRACTION_BACKEND='openai', OPENROUTER_API_KEY='sk-or-test'):
            with patch.object(profile_extraction, 'extract_with_openai', return_value=None) as call:
                profile_extraction.extract_profile(conversation)

        call.assert_called_once()

    def test_a_long_history_is_capped_and_keeps_the_recent_end(self):
        from .profile_extraction import build_transcript

        messages = (
            [{'direction': 'in', 'text': 'Chuyện cũ từ ba tháng trước ' + str(i)} for i in range(200)]
            + [{'direction': 'in', 'text': 'Giờ em muốn đặt lịch khám thứ Bảy'}]
        )

        with override_settings(PROFILE_EXTRACTION_MAX_CHARS=400):
            transcript = build_transcript(messages)

        self.assertLessEqual(len(transcript), 400)
        self.assertIn('đặt lịch khám thứ Bảy', transcript)
        # Không để lại một dòng bị cắt cụt ở đầu.
        self.assertTrue(transcript.startswith('Khách: '))


class OpenAICompatibleExtractionTests(TestCase):
    """
    Lượt gọi HTTP tới endpoint OpenAI-compatible.

    Không gắn vào một nhà cung cấp nào: cùng hình dạng request này chạy với
    OpenRouter, OpenAI, Groq, DeepSeek hay một máy chủ tự dựng.
    """

    def _reply(self, payload_json):
        from unittest.mock import Mock

        response = Mock()
        response.status_code = 200
        response.json.return_value = {
            'choices': [{'message': {'content': payload_json}}]
        }
        return response

    def test_a_json_reply_becomes_a_profile(self):
        from unittest.mock import patch

        from . import profile_extraction

        reply = self._reply(
            '{"name": "Chị Lan", "phone": "", "address": "Hà Nội", '
            '"interests": ["gói phục hồi 10 buổi"], '
            '"need_text": "Khách hỏi gói phục hồi sau mổ dây chằng", '
            '"intent": "tu_van", "urgency": "trung_binh"}'
        )

        with override_settings(
            OPENROUTER_API_KEY='sk-or-test',
            PROFILE_EXTRACTION_API_URL='https://openrouter.ai/api/v1/chat/completions',
            PROFILE_EXTRACTION_ALLOWED_HOSTS=['openrouter.ai'],
        ):
            with patch.object(profile_extraction.requests, 'post', return_value=reply) as post:
                profile = profile_extraction.extract_with_openai('Khách: ...')

        self.assertEqual(profile['name'], 'Chị Lan')
        self.assertEqual(profile['intent'], 'tu_van')
        self.assertEqual(profile['interests'], ['gói phục hồi 10 buổi'])
        self.assertEqual(profile['backend'], 'openai')

        sent = post.call_args.kwargs['json']
        self.assertEqual(sent['response_format']['type'], 'json_schema')
        # Nhiệt độ 0: chạy lại cùng một hội thoại không được ra hai hồ sơ khác nhau.
        self.assertEqual(sent['temperature'], 0)
        self.assertEqual(
            post.call_args.kwargs['headers']['Authorization'], 'Bearer sk-or-test'
        )

    def test_a_reply_wrapped_in_a_code_fence_is_still_read(self):
        """Khai json_schema không đảm bảo mọi nhà cung cấp trả JSON trần."""
        from unittest.mock import patch

        from . import profile_extraction

        reply = self._reply(
            '```json\n{"name": "", "phone": "0912345678", "address": "", '
            '"interests": [], "need_text": "", "intent": "hoi_gia", '
            '"urgency": "thap"}\n```'
        )

        with override_settings(
            OPENROUTER_API_KEY='sk-or-test',
            PROFILE_EXTRACTION_API_URL='https://openrouter.ai/api/v1/chat/completions',
            PROFILE_EXTRACTION_ALLOWED_HOSTS=['openrouter.ai'],
        ):
            with patch.object(profile_extraction.requests, 'post', return_value=reply):
                profile = profile_extraction.extract_with_openai('Khách: ...')

        self.assertEqual(profile['intent'], 'hoi_gia')

    def test_an_endpoint_outside_the_allowlist_is_never_called(self):
        """
        URL này đến từ biến môi trường. Một biến bị sửa không được phép biến
        worker thành công cụ gọi vào mạng nội bộ.
        """
        from unittest.mock import patch

        from . import profile_extraction

        with override_settings(
            OPENROUTER_API_KEY='sk-or-test',
            PROFILE_EXTRACTION_API_URL='http://169.254.169.254/latest/meta-data/',
            PROFILE_EXTRACTION_ALLOWED_HOSTS=['openrouter.ai'],
        ):
            with patch.object(profile_extraction.requests, 'post') as post:
                profile = profile_extraction.extract_with_openai('Khách: ...')

        self.assertIsNone(profile)
        post.assert_not_called()

    def test_an_http_error_falls_back_instead_of_crashing_the_task(self):
        from unittest.mock import Mock, patch

        from . import profile_extraction

        response = Mock()
        response.status_code = 429
        response.text = 'rate limited'

        # Tắt thử lại: test này nói về "rơi về quy tắc chứ không chết", còn
        # nhánh thử lại có nhóm test riêng. Không tắt thì nó ngủ thật 46 giây.
        with override_settings(
            OPENROUTER_API_KEY='sk-or-test',
            PROFILE_EXTRACTION_API_URL='https://openrouter.ai/api/v1/chat/completions',
            PROFILE_EXTRACTION_ALLOWED_HOSTS=['openrouter.ai'],
            PROFILE_EXTRACTION_RETRY_ATTEMPTS=0,
        ):
            with patch.object(profile_extraction.requests, 'post', return_value=response):
                self.assertIsNone(profile_extraction.extract_with_openai('Khách: ...'))

    def test_a_network_failure_falls_back_instead_of_crashing_the_task(self):
        from unittest.mock import patch

        import requests as requests_lib

        from . import profile_extraction

        with override_settings(
            OPENROUTER_API_KEY='sk-or-test',
            PROFILE_EXTRACTION_API_URL='https://openrouter.ai/api/v1/chat/completions',
            PROFILE_EXTRACTION_ALLOWED_HOSTS=['openrouter.ai'],
            PROFILE_EXTRACTION_RETRY_ATTEMPTS=0,
        ):
            with patch.object(
                profile_extraction.requests, 'post',
                side_effect=requests_lib.Timeout('too slow'),
            ):
                self.assertIsNone(profile_extraction.extract_with_openai('Khách: ...'))

    def test_the_model_default_follows_the_backend(self):
        from unittest.mock import patch

        from . import profile_extraction

        reply = self._reply(
            '{"name": "", "phone": "", "address": "", "interests": [], '
            '"need_text": "", "intent": "", "urgency": ""}'
        )

        with override_settings(
            OPENROUTER_API_KEY='sk-or-test',
            PROFILE_EXTRACTION_MODEL='',
            PROFILE_EXTRACTION_API_URL='https://openrouter.ai/api/v1/chat/completions',
            PROFILE_EXTRACTION_ALLOWED_HOSTS=['openrouter.ai'],
        ):
            with patch.object(profile_extraction.requests, 'post', return_value=reply) as post:
                profile_extraction.extract_with_openai('Khách: ...')

        self.assertEqual(
            post.call_args.kwargs['json']['model'],
            profile_extraction.DEFAULT_OPENAI_MODEL,
        )


class LlmJsonTests(TestCase):
    """
    Gỡ JSON khỏi câu trả lời của mô hình.

    Helper này giờ dùng chung cho cả đọc ảnh lẫn đọc hồ sơ, nên nó phải chịu
    được cả ba kiểu trả lời hay gặp - không nơi gọi nào được tự viết lại.
    """

    def test_a_bare_json_object(self):
        from .llm_json import parse_json_object

        self.assertEqual(parse_json_object('{"a": 1}'), {'a': 1})

    def test_a_fenced_json_object(self):
        from .llm_json import parse_json_object

        self.assertEqual(parse_json_object('```json\n{"a": 1}\n```'), {'a': 1})

    def test_prose_before_the_json(self):
        from .llm_json import parse_json_object

        self.assertEqual(
            parse_json_object('Đây là kết quả:\n{"a": 1}\nHy vọng giúp được bạn.'),
            {'a': 1},
        )

    def test_nothing_parseable_raises(self):
        import json

        from .llm_json import parse_json_object

        with self.assertRaises(json.JSONDecodeError):
            parse_json_object('xin lỗi, tôi không đọc được ảnh này')

    def test_image_extraction_still_reaches_the_same_parser(self):
        """Refactor không được đổi hành vi của đường đọc ảnh."""
        from .image_extraction import _parse_json_response

        self.assertEqual(_parse_json_response('```\n{"image_type": "product"}\n```'),
                         {'image_type': 'product'})


class RefreshModeTests(IngestFixture):
    """
    Chế độ làm mới của lệnh backfill.

    Nó tồn tại vì một hệ quả thật trên asa.arar.vn: quy tắc chỉ-lấp-ô-trống bảo
    vệ dữ liệu người trực, nhưng bảo vệ luôn cả những giá trị dở mà bảng từ khoá
    cũ để lại. 2.423/2.521 hồ sơ có ``needs_latest`` kiểu "1. Địa chỉ của trung
    tâm ở đâu?" và sẽ giữ nguyên câu đó mãi dù mô hình đã đọc đúng nhu cầu.

    Ranh giới của nó là phần quan trọng nhất, nên mỗi ranh giới có một test.
    """

    def _profile(self, **over):
        profile = {
            # Làm mới chỉ chạy trên hồ sơ do mô hình đọc ra; hồ sơ 'rules' thuần
            # bị chặn có chủ đích (xem RefreshNeverDowngradesTests).
            'backend': 'rules+openai',
            'name': 'Tên mô hình đọc',
            'phone': '0988888888',
            'address': 'Địa chỉ mô hình đọc',
            'interests': ['gói phục hồi 10 buổi'],
            'need_text': 'Khách bị rách dây chằng, muốn đặt lịch phục hồi chức năng',
            'intent': 'dat_lich',
            'urgency': 'trung_binh',
        }
        profile.update(over)
        return profile

    def _existing_customer(self, source='transcript_extraction'):
        return Customer.objects.create(
            company=self.company_a,
            conversation=self.conv_a,
            name='Tên cũ',
            phone='0911111111',
            address='Địa chỉ cũ',
            needs_latest='1. Địa chỉ của trung tâm ở đâu?',
            source=source,
        )

    def test_without_refresh_the_old_value_survives(self):
        """Hành vi mặc định không được đổi: tác vụ nền vẫn chỉ lấp ô trống."""
        self._existing_customer()

        apply_profile(self.conv_a, self._profile())

        customer = Customer.objects.get(conversation=self.conv_a)
        self.assertEqual(customer.needs_latest, '1. Địa chỉ của trung tâm ở đâu?')

    def test_refresh_replaces_a_machine_written_need(self):
        self._existing_customer()

        apply_profile(self.conv_a, self._profile(), refresh=True)

        customer = Customer.objects.get(conversation=self.conv_a)
        self.assertEqual(
            customer.needs_latest,
            'Khách bị rách dây chằng, muốn đặt lịch phục hồi chức năng',
        )

    def test_refresh_fills_the_product_column_too(self):
        self._existing_customer()

        apply_profile(self.conv_a, self._profile(), refresh=True)

        customer = Customer.objects.get(conversation=self.conv_a)
        self.assertEqual(customer.products_latest, 'gói phục hồi 10 buổi')

    def test_refresh_leaves_a_record_it_did_not_write_alone(self):
        """Hồ sơ đến từ nguồn khác (import, webhook) không phải của máy đọc."""
        self._existing_customer(source='gsheet_import')

        apply_profile(self.conv_a, self._profile(), refresh=True)

        customer = Customer.objects.get(conversation=self.conv_a)
        self.assertEqual(customer.needs_latest, '1. Địa chỉ của trung tâm ở đâu?')

    def test_refresh_never_touches_name_phone_or_address(self):
        """
        Ba trường này không đọc lại được từ đâu khác. Một lần mô hình đọc nhầm
        là mất số điện thoại đúng, nên chúng đứng ngoài chế độ làm mới.
        """
        self._existing_customer()

        apply_profile(self.conv_a, self._profile(), refresh=True)

        customer = Customer.objects.get(conversation=self.conv_a)
        self.assertEqual(customer.name, 'Tên cũ')
        self.assertEqual(customer.phone, '0911111111')
        self.assertEqual(customer.address, 'Địa chỉ cũ')

    def test_refresh_never_touches_the_sales_table(self):
        """
        Trên asa.arar.vn toàn bộ hồ sơ Sales đến từ Google Sheet do người nhập.
        Ghi đè lên đó là xoá việc của sales, không phải sửa dữ liệu máy đọc sai.
        """
        sales_customer = SalesCustomer.objects.create(
            company=self.company_a,
            phone='0911111111',
            name='Khách nhập tay',
            need_type_latest='mua_hang',
            product_interest_latest='Gói do sales nhập',
            social_ids={'facebook_psid': 'aaa111'},
        )

        apply_profile(self.conv_a, self._profile(phone='0911111111'), refresh=True)

        sales_customer.refresh_from_db()
        self.assertEqual(sales_customer.need_type_latest, 'mua_hang')
        self.assertEqual(sales_customer.product_interest_latest, 'Gói do sales nhập')

    def test_refresh_does_not_downgrade_a_sentence_into_a_code(self):
        """Không có need_text thì giữ nguyên câu cũ, đừng thay bằng mã ý định."""
        self._existing_customer()

        apply_profile(self.conv_a, self._profile(need_text=''), refresh=True)

        customer = Customer.objects.get(conversation=self.conv_a)
        self.assertEqual(customer.needs_latest, '1. Địa chỉ của trung tâm ở đâu?')


class RefreshNeverDowngradesTests(IngestFixture):
    """
    Làm mới chỉ được phép ghi khi mô hình thật sự đọc ra.

    Lỗi này xuất hiện trong lần backfill thật đầu tiên: OpenRouter hết credit
    và trả 402 cho mọi lượt, extract_profile lặng lẽ rơi về bảng từ khoá, và hồ
    sơ trả về trông y hệt - chỉ khác mỗi ``backend``. Nếu chế độ làm mới không
    phân biệt, lần chạy lại sẽ ghi đè bản tóm tắt tốt của mô hình bằng câu
    nguyên văn của bảng từ khoá.
    """

    def _customer_with_a_model_summary(self):
        return Customer.objects.create(
            company=self.company_a,
            conversation=self.conv_a,
            needs_latest='Khách bị rách dây chằng, muốn đặt lịch phục hồi chức năng',
            source='transcript_extraction',
        )

    def test_a_rules_only_profile_never_overwrites_a_model_summary(self):
        self._customer_with_a_model_summary()

        apply_profile(
            self.conv_a,
            {
                'backend': 'rules',
                'name': '', 'phone': '', 'address': '',
                'interests': [],
                'need_text': 'cho em hỏi chút ạ',
                'intent': 'tu_van', 'urgency': '',
            },
            refresh=True,
        )

        customer = Customer.objects.get(conversation=self.conv_a)
        self.assertEqual(
            customer.needs_latest,
            'Khách bị rách dây chằng, muốn đặt lịch phục hồi chức năng',
        )

    def test_a_model_backed_profile_still_refreshes(self):
        self._customer_with_a_model_summary()

        apply_profile(
            self.conv_a,
            {
                'backend': 'rules+openai',
                'name': '', 'phone': '', 'address': '',
                'interests': [],
                'need_text': 'Khách đã mổ xong, giờ hỏi lộ trình tập 10 buổi',
                'intent': 'tu_van', 'urgency': '',
            },
            refresh=True,
        )

        customer = Customer.objects.get(conversation=self.conv_a)
        self.assertEqual(
            customer.needs_latest,
            'Khách đã mổ xong, giờ hỏi lộ trình tập 10 buổi',
        )

    def test_backend_detection(self):
        from .customer_ingest import profile_is_model_backed

        self.assertTrue(profile_is_model_backed({'backend': 'rules+openai'}))
        self.assertTrue(profile_is_model_backed({'backend': 'rules+claude'}))
        self.assertFalse(profile_is_model_backed({'backend': 'rules'}))
        self.assertFalse(profile_is_model_backed({'backend': 'metadata'}))
        self.assertFalse(profile_is_model_backed({}))


class BackfillCircuitBreakerTests(IngestFixture):
    """
    Lệnh backfill phải dừng khi mô hình liên tục không gọi được.

    Không có cầu dao, lệnh vẫn chạy hết 2.500 hội thoại và vẫn báo thành công,
    nhưng thứ ghi ra là chất lượng bảng từ khoá.
    """

    def test_it_stops_instead_of_silently_writing_keyword_quality_data(self):
        from io import StringIO
        from unittest.mock import patch

        from django.core.management import call_command
        from django.core.management.base import CommandError

        from core.models import Conversation, Message

        for i in range(40):
            conv = Conversation.objects.create(
                session_id=f'fb_breaker_{i}',
                channel='facebook',
                user_id=f'psid_breaker_{i}',
                company=self.company_a,
            )
            Message.objects.create(
                session_id=conv.session_id,
                direction='in',
                text='Em muốn hỏi giá gói phục hồi chức năng sau mổ ạ',
            )

        rules_only = {
            'backend': 'rules',
            'name': '', 'phone': '', 'address': '',
            'interests': [], 'need_text': 'Em muốn hỏi giá',
            'intent': 'hoi_gia', 'urgency': '',
        }

        with patch('core.profile_extraction.resolve_backend', return_value='openai'), \
             patch(
                 'core.management.commands.backfill_customer_profiles.'
                 'Command.MODEL_FAILURE_LIMIT', 15
             ), \
             patch('core.profile_extraction.extract_profile', return_value=rules_only):
            with self.assertRaises(CommandError) as ctx:
                call_command(
                    'backfill_customer_profiles', '--refresh', stdout=StringIO(),
                )

        self.assertIn('không gọi được mô hình', str(ctx.exception))


class TransientProviderErrorTests(TestCase):
    """
    402 ``in_flight_budget_exhausted`` là lỗi tự hết, không phải lỗi chết người.

    OpenRouter dùng 402 cho cả "hết tiền" lẫn "ngân sách request đang bay bị
    cạn". Vế thứ hai tự hồi khi các request trước settle - đo thực tế cho thấy
    cùng một khoá, cùng một phút, gọi cách ra là thành công. Coi mọi 402 là
    hỏng hẳn khiến lệnh backfill 2.500 hội thoại chết ở khoảng thứ 200 dù tài
    khoản vẫn dùng được.
    """

    def _resp(self, status, body=None):
        from unittest.mock import Mock

        r = Mock()
        r.status_code = status
        r.text = 'in_flight_budget_exhausted'
        r.json.return_value = body or {
            'choices': [{'message': {'content':
                '{"name":"","phone":"","address":"","interests":[],'
                '"need_text":"","intent":"","urgency":""}'}}]
        }
        return r

    def _settings(self):
        return override_settings(
            OPENROUTER_API_KEY='sk-or-test',
            PROFILE_EXTRACTION_API_URL='https://openrouter.ai/api/v1/chat/completions',
            PROFILE_EXTRACTION_ALLOWED_HOSTS=['openrouter.ai'],
            PROFILE_EXTRACTION_RETRY_ATTEMPTS=3,
        )

    def test_a_402_is_retried_and_can_succeed(self):
        from unittest.mock import patch

        from . import profile_extraction

        replies = [self._resp(402), self._resp(402), self._resp(200)]

        with self._settings():
            with patch.object(profile_extraction.requests, 'post', side_effect=replies) as post:
                with patch('time.sleep'):  # không chờ thật trong test
                    profile = profile_extraction.extract_with_openai('Khách: ...')

        self.assertIsNotNone(profile)
        self.assertEqual(post.call_count, 3)

    def test_a_400_is_not_retried(self):
        """Sai schema hay sai model thì thử lại bao nhiêu lần cũng thế."""
        from unittest.mock import patch

        from . import profile_extraction

        with self._settings():
            with patch.object(profile_extraction.requests, 'post', return_value=self._resp(400)) as post:
                with patch('time.sleep'):
                    profile = profile_extraction.extract_with_openai('Khách: ...')

        self.assertIsNone(profile)
        self.assertEqual(post.call_count, 1)

    def test_retries_are_bounded(self):
        from unittest.mock import patch

        from . import profile_extraction

        with self._settings():
            with patch.object(profile_extraction.requests, 'post', return_value=self._resp(402)) as post:
                with patch('time.sleep'):
                    profile = profile_extraction.extract_with_openai('Khách: ...')

        self.assertIsNone(profile)
        self.assertEqual(post.call_count, 4)  # 1 lần đầu + 3 lần thử lại

    def test_retries_can_be_turned_off(self):
        from unittest.mock import patch

        from . import profile_extraction

        with self._settings(), override_settings(PROFILE_EXTRACTION_RETRY_ATTEMPTS=0):
            with patch.object(profile_extraction.requests, 'post', return_value=self._resp(402)) as post:
                with patch('time.sleep'):
                    profile_extraction.extract_with_openai('Khách: ...')

        self.assertEqual(post.call_count, 1)
