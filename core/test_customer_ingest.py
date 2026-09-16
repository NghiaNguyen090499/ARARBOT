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
