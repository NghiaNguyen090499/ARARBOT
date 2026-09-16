"""
Phạm vi dữ liệu đang xem: mặc định, cách đổi, và ai được đổi sang đâu.

Bối cảnh: trên asa.arar.vn, ``/customers/`` và ``/sales/`` hiện trống với tài
khoản quản trị trong khi cơ sở dữ liệu có 1.930 hội thoại. Nguyên nhân không
phải lỗi truy vấn — ``_superuser_company()`` tự chọn workspace khi superuser
tình cờ có đúng một ``UserRole``, và role đó trỏ vào không gian cá nhân rỗng
sinh ra lúc đăng nhập Google. Việc chọn diễn ra âm thầm nên không có cách nào
nhận ra từ giao diện.

Hai điều được khoá lại ở đây: quản trị viên mặc định thấy toàn hệ thống, và
phạm vi đang xem luôn hiện trên trang.
"""
from django.contrib.auth import get_user_model
from django.contrib.sessions.backends.db import SessionStore
from django.test import Client, RequestFactory, TestCase
from django.urls import reverse

from .admin_models import Company, UserRole
from .company_scope import (
    ACTIVE_COMPANY_SESSION_KEY,
    ALL_COMPANIES,
    resolve_ingest_company,
    resolve_request_company,
    selectable_companies,
)

User = get_user_model()


class ScopeFixture(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.clinic = Company.objects.create(name='Phòng khám IRC', code='IRC')
        cls.shop = Company.objects.create(name='Điện thoại Việt', code='DTV')
        # Không gian cá nhân tự sinh khi đăng nhập Google — rỗng, và chính nó
        # là thứ superuser bị gán vào nhầm.
        cls.personal = Company.objects.create(name='Không gian của Root', code='PERSONAL')

        cls.root = User.objects.create_superuser(
            username='root@test', email='root@test', password='pw-root-123456'
        )
        UserRole.objects.create(user=cls.root, company=cls.personal, role='admin')

        cls.staff = User.objects.create_user(
            username='staff@test', email='staff@test', password='pw-staff-123456'
        )
        UserRole.objects.create(user=cls.staff, company=cls.clinic, role='manager')

    def _request(self, user):
        request = RequestFactory().get('/sales/')
        request.user = user
        request.session = SessionStore()
        return request


class SuperuserDefaultScopeTests(ScopeFixture):
    def test_superuser_sees_every_company_by_default(self):
        """Regression: một UserRole lẻ không được âm thầm thu hẹp phạm vi."""
        company, sees_all = resolve_request_company(self._request(self.root))

        self.assertIsNone(company)
        self.assertTrue(sees_all)

    def test_superuser_can_narrow_to_one_workspace(self):
        request = self._request(self.root)
        request.session[ACTIVE_COMPANY_SESSION_KEY] = str(self.clinic.pk)

        company, sees_all = resolve_request_company(request)

        self.assertEqual(company, self.clinic)
        self.assertFalse(sees_all)

    def test_superuser_can_go_back_to_seeing_everything(self):
        request = self._request(self.root)
        request.session[ACTIVE_COMPANY_SESSION_KEY] = ALL_COMPANIES

        company, sees_all = resolve_request_company(request)

        self.assertIsNone(company)
        self.assertTrue(sees_all)

    def test_selection_pointing_at_a_disabled_company_falls_back(self):
        self.clinic.is_active = False
        self.clinic.save(update_fields=['is_active'])
        request = self._request(self.root)
        request.session[ACTIVE_COMPANY_SESSION_KEY] = str(self.clinic.pk)

        company, sees_all = resolve_request_company(request)

        self.assertIsNone(company)
        self.assertTrue(sees_all)
        self.assertNotIn(ACTIVE_COMPANY_SESSION_KEY, request.session)

    def test_a_corrupt_selection_does_not_raise(self):
        request = self._request(self.root)
        request.session[ACTIVE_COMPANY_SESSION_KEY] = 'not-a-uuid'

        company, sees_all = resolve_request_company(request)

        self.assertIsNone(company)
        self.assertTrue(sees_all)


class MemberScopeTests(ScopeFixture):
    def test_member_is_scoped_to_their_own_company(self):
        company, sees_all = resolve_request_company(self._request(self.staff))

        self.assertEqual(company, self.clinic)
        self.assertFalse(sees_all)

    def test_member_selection_of_a_foreign_company_is_ignored(self):
        request = self._request(self.staff)
        request.session[ACTIVE_COMPANY_SESSION_KEY] = str(self.shop.pk)

        company, sees_all = resolve_request_company(request)

        self.assertEqual(company, self.clinic)
        self.assertFalse(sees_all)

    def test_member_with_two_roles_can_pick_either(self):
        UserRole.objects.create(user=self.staff, company=self.shop, role='agent')
        request = self._request(self.staff)
        request.session[ACTIVE_COMPANY_SESSION_KEY] = str(self.shop.pk)

        company, _ = resolve_request_company(request)

        self.assertEqual(company, self.shop)


class SelectableCompaniesTests(ScopeFixture):
    def test_superuser_may_open_every_active_company(self):
        names = {c.name for c in selectable_companies(self.root)}

        self.assertEqual(names, {'Phòng khám IRC', 'Điện thoại Việt', 'Không gian của Root'})

    def test_member_only_sees_companies_they_belong_to(self):
        self.assertEqual(selectable_companies(self.staff), [self.clinic])


class WorkspaceSwitchViewTests(ScopeFixture):
    def test_superuser_switches_workspace(self):
        client = Client()
        client.force_login(self.root)

        response = client.post(
            reverse('workspace_switch'),
            {'company': str(self.clinic.pk), 'next': '/sales/'},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(client.session[ACTIVE_COMPANY_SESSION_KEY], str(self.clinic.pk))

    def test_superuser_switches_back_to_all_companies(self):
        client = Client()
        client.force_login(self.root)
        client.post(reverse('workspace_switch'), {'company': str(self.clinic.pk)})

        client.post(reverse('workspace_switch'), {'company': ALL_COMPANIES})

        self.assertEqual(client.session[ACTIVE_COMPANY_SESSION_KEY], ALL_COMPANIES)

    def test_member_cannot_switch_into_a_company_they_do_not_belong_to(self):
        client = Client()
        client.force_login(self.staff)

        client.post(reverse('workspace_switch'), {'company': str(self.shop.pk)})

        self.assertNotIn(ACTIVE_COMPANY_SESSION_KEY, client.session)

    def test_member_cannot_ask_to_see_all_companies(self):
        client = Client()
        client.force_login(self.staff)

        client.post(reverse('workspace_switch'), {'company': ALL_COMPANIES})

        self.assertNotIn(ACTIVE_COMPANY_SESSION_KEY, client.session)

    def test_redirect_target_outside_the_site_is_dropped(self):
        client = Client()
        client.force_login(self.root)

        response = client.post(
            reverse('workspace_switch'),
            {'company': str(self.clinic.pk), 'next': 'https://evil.example.com/'},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, '/')

    def test_unknown_workspace_is_a_404_not_a_crash(self):
        client = Client()
        client.force_login(self.root)

        response = client.post(reverse('workspace_switch'), {'company': 'not-a-uuid'})

        self.assertEqual(response.status_code, 404)


class WorkspaceVisibilityTests(ScopeFixture):
    """Trang phải nói rõ đang xem phạm vi nào."""

    def test_page_names_the_active_workspace(self):
        client = Client()
        client.force_login(self.staff)

        response = client.get('/sales/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Phòng khám IRC')

    def test_superuser_sees_the_all_companies_option(self):
        client = Client()
        client.force_login(self.root)

        response = client.get('/sales/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Tất cả công ty')

    def test_empty_state_says_which_workspace_is_empty(self):
        client = Client()
        client.force_login(self.staff)

        response = client.get('/customers/')

        self.assertContains(response, 'Chưa có khách hàng nào trong Phòng khám IRC')


class DefaultCompanyTests(ScopeFixture):
    def test_ingest_never_invents_a_company(self):
        """
        ``get_or_create_default_company()`` tạo mới công ty 'Mobile City' khi
        không tìm thấy. Trên một tenant khác, lần ghi tự động đầu tiên sẽ đẻ ra
        một công ty lạ rồi chôn dữ liệu khách thật vào đó.
        """
        from django.contrib.auth.models import AnonymousUser

        request = RequestFactory().post('/flowise/webhook/')
        request.user = AnonymousUser()
        request.session = SessionStore()

        company = resolve_ingest_company(request)

        self.assertIsNone(company)
        self.assertFalse(Company.objects.filter(slug='mobilecity').exists())
