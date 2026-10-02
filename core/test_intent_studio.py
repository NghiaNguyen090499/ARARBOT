import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .admin_models import Company, UserRole
from .facebook_models import FacebookPage
from .models import ApiToken, CompanyIntent, IntentVersion


class IntentStudioTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.admin_user = user_model.objects.create_user(username='intent-admin', password='test-password')
        self.viewer_user = user_model.objects.create_user(username='intent-viewer', password='test-password')
        self.company = Company.objects.create(name='Phòng khám An Tâm', code='AN_TAM', created_by=self.admin_user)
        UserRole.objects.create(user=self.admin_user, company=self.company, role='admin', created_by=self.admin_user)
        UserRole.objects.create(user=self.viewer_user, company=self.company, role='viewer', created_by=self.admin_user)

    def post_json(self, route_name, payload):
        return self.client.post(
            reverse(route_name),
            data=json.dumps(payload),
            content_type='application/json',
        )

    def make_page(self, page_id='100000000000001', name='Phòng khám An Tâm - CS1', user=None):
        return FacebookPage.objects.create(
            user=user or self.admin_user,
            company=self.company,
            page_id=page_id,
            page_name=name,
            app_id='app-id',
            app_secret='app-secret',
        )

    def test_full_draft_test_publish_flow(self):
        self.client.force_login(self.admin_user)
        page = self.client.get(reverse('intent_studio'))
        self.assertEqual(page.status_code, 200)

        generated = self.post_json(
            'api_intent_generate',
            {'business_description': 'Tôi vận hành phòng khám nha khoa, tư vấn và đặt lịch cho bệnh nhân.'},
        )
        self.assertEqual(generated.status_code, 200)
        proposal = generated.json()
        self.assertEqual(proposal['domain'], 'healthcare')
        self.assertGreaterEqual(len(proposal['intents']), 4)

        saved = self.post_json('api_intent_save', proposal)
        self.assertEqual(saved.status_code, 200)
        owned = CompanyIntent.objects.filter(owner=self.admin_user, facebook_page__isnull=True)
        self.assertEqual(owned.count(), len(proposal['intents']))

        tested = self.post_json('api_intent_test', {'text': 'Tôi muốn đặt lịch khám.'})
        self.assertEqual(tested.status_code, 200)
        self.assertTrue(tested.json()['matched'])

        published = self.post_json('api_intent_publish', {'note': 'Version đầu tiên'})
        self.assertEqual(published.status_code, 200)
        self.assertEqual(published.json()['version'], 1)
        self.assertEqual(IntentVersion.objects.filter(owner=self.admin_user).count(), 1)
        self.assertFalse(owned.exclude(status='published').exists())

        runtime = self.client.get(reverse('api_intent_runtime'))
        self.assertEqual(runtime.status_code, 200)
        self.assertTrue(runtime.json()['intents'])
        self.assertTrue(all(item['status'] == 'published' for item in runtime.json()['intents']))

        self.client.logout()
        ApiToken.objects.create(name='Core bot An Tâm', company=self.company, token='tenant-runtime-token')
        bot_runtime = self.client.get(
            reverse('api_intent_runtime'),
            HTTP_AUTHORIZATION='Bearer tenant-runtime-token',
        )
        self.assertEqual(bot_runtime.status_code, 200)
        self.assertEqual(bot_runtime.json()['company_id'], str(self.company.id))

        unscoped_token = ApiToken.objects.create(name='Token cũ', token='unscoped-token')
        rejected = self.client.get(
            reverse('api_intent_runtime'),
            HTTP_AUTHORIZATION=f'Bearer {unscoped_token.token}',
        )
        self.assertEqual(rejected.status_code, 403)

    def test_catalog_is_owned_by_account_not_shared_across_users(self):
        """
        Catalog khoá theo tài khoản, nên người khác trong cùng công ty làm việc
        trên bộ intent của riêng họ.

        Trước đây vai trò ``viewer`` bị chặn sửa catalog *của công ty*. Từ khi
        khoá theo tài khoản thì không còn catalog dùng chung để mà chặn: mỗi
        người chỉ chạm được đúng dữ liệu của mình.
        """
        self.client.force_login(self.viewer_user)
        response = self.post_json(
            'api_intent_generate',
            {'business_description': 'Một mô tả doanh nghiệp đủ dài để kiểm tra phạm vi.'},
        )
        self.assertEqual(response.status_code, 200)
        self.post_json('api_intent_save', response.json())

        self.assertTrue(CompanyIntent.objects.filter(owner=self.viewer_user).exists())
        self.assertFalse(CompanyIntent.objects.filter(owner=self.admin_user).exists())

    def test_each_facebook_page_keeps_its_own_catalog(self):
        clinic = self.make_page(page_id='111', name='Phòng khám An Tâm')
        bistro = self.make_page(page_id='222', name='Bếp An Tâm')
        self.client.force_login(self.admin_user)

        self.post_json('api_intent_apply_pack', {'slug': 'healthcare', 'facebook_page': str(clinic.pk)})
        self.post_json('api_intent_apply_pack', {'slug': 'restaurant', 'facebook_page': str(bistro.pk)})

        clinic_keys = set(CompanyIntent.objects.filter(
            owner=self.admin_user, facebook_page=clinic,
        ).values_list('key', flat=True))
        bistro_keys = set(CompanyIntent.objects.filter(
            owner=self.admin_user, facebook_page=bistro,
        ).values_list('key', flat=True))

        self.assertIn('symptom_report', clinic_keys)
        self.assertIn('table_booking', bistro_keys)
        self.assertNotIn('table_booking', clinic_keys)
        self.assertNotIn('symptom_report', bistro_keys)

        clinic.refresh_from_db()
        bistro.refresh_from_db()
        self.assertEqual(clinic.industry, 'healthcare')
        self.assertEqual(bistro.industry, 'restaurant')

        # Bộ mặc định của tài khoản không bị hai Page kia đụng vào.
        self.assertFalse(
            CompanyIntent.objects.filter(owner=self.admin_user, facebook_page__isnull=True).exists()
        )

    def test_page_cannot_be_targeted_by_another_account(self):
        page = self.make_page(page_id='333', name='Page của admin')
        self.client.force_login(self.viewer_user)
        response = self.post_json(
            'api_intent_apply_pack', {'slug': 'healthcare', 'facebook_page': str(page.pk)},
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(CompanyIntent.objects.filter(facebook_page=page).exists())

    def test_switching_industry_retires_the_previous_pack_only(self):
        """Đổi lĩnh vực là thay thế: pack cũ được lưu trữ, bản tự viết giữ nguyên."""
        self.client.force_login(self.admin_user)
        self.post_json('api_intent_apply_pack', {'slug': 'fashion'})

        mine = self.post_json('api_intent_create', {
            'name': 'Câu hỏi riêng của tôi',
            'key': 'cau-hoi-rieng',
            'action_type': 'bot_reply',
        })
        self.assertEqual(mine.status_code, 200)

        switched = self.post_json('api_intent_apply_pack', {'slug': 'healthcare'})
        self.assertEqual(switched.status_code, 200)
        self.assertTrue(switched.json()['retired'])

        live = CompanyIntent.objects.filter(
            owner=self.admin_user, facebook_page__isnull=True,
        ).exclude(status=CompanyIntent.STATUS_ARCHIVED)
        live_keys = set(live.values_list('key', flat=True))

        self.assertIn('symptom_report', live_keys)
        self.assertIn('cau-hoi-rieng', live_keys, 'intent người dùng tự viết không được dọn')
        self.assertNotIn('size_advice', live_keys, 'intent của pack cũ phải được lưu trữ')

    def test_general_pack_merge_can_be_turned_off(self):
        self.client.force_login(self.admin_user)
        self.post_json('api_intent_apply_pack', {'slug': 'fashion', 'include_general': False})
        keys = set(CompanyIntent.objects.filter(owner=self.admin_user).values_list('key', flat=True))
        self.assertIn('size_advice', keys)
        self.assertNotIn('pricing', keys, 'không bật thì không được tự gộp bộ intent nền')

    def test_unknown_domain_is_rejected(self):
        self.client.force_login(self.admin_user)
        response = self.post_json('api_intent_create', {
            'name': 'Tư vấn sản phẩm',
            'action_type': 'bot_reply',
            'domain': 'retail',
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn('retail', response.json()['error'])

    def test_runtime_serves_the_catalog_of_the_requested_page(self):
        clinic = self.make_page(page_id='444', name='Phòng khám')
        self.client.force_login(self.admin_user)
        self.post_json('api_intent_apply_pack', {'slug': 'healthcare', 'facebook_page': str(clinic.pk)})
        self.post_json('api_intent_publish', {'facebook_page': str(clinic.pk)})
        self.client.logout()

        ApiToken.objects.create(name='Core bot', company=self.company, token='page-runtime-token')
        response = self.client.get(
            reverse('api_intent_runtime') + '?page_id=444',
            HTTP_AUTHORIZATION='Bearer page-runtime-token',
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['industry'], 'healthcare')
        self.assertFalse(body['used_default_catalog'])
        self.assertIn('symptom_report', {item['key'] for item in body['intents']})

    def test_runtime_falls_back_to_the_account_catalog_for_a_new_page(self):
        fresh = self.make_page(page_id='555', name='Page vừa kết nối')
        self.client.force_login(self.admin_user)
        self.post_json('api_intent_apply_pack', {'slug': 'healthcare'})
        self.post_json('api_intent_publish', {})
        self.client.logout()

        ApiToken.objects.create(name='Core bot', company=self.company, token='fallback-token')
        response = self.client.get(
            reverse('api_intent_runtime') + f'?page_id={fresh.page_id}',
            HTTP_AUTHORIZATION='Bearer fallback-token',
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body['used_default_catalog'])
        self.assertTrue(body['intents'])

    def test_anonymous_user_is_redirected(self):
        response = self.client.get(reverse('intent_studio'))
        self.assertEqual(response.status_code, 302)
