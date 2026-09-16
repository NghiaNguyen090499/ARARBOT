import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .admin_models import Company, UserRole
from .models import BotConfig, CompanyIntent, IntentVersion
from .onboarding import build_checklist


class InlineIndustryOnboardingTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.user = user_model.objects.create_user(
            username='onboarding-admin@example.com',
            email='onboarding-admin@example.com',
            password='test-password',
        )
        self.company = Company.objects.create(
            name='Onboarding Demo',
            code='ONBOARDING_DEMO',
            slug='onboarding-demo',
            created_by=self.user,
        )
        UserRole.objects.create(
            user=self.user,
            company=self.company,
            role='admin',
            created_by=self.user,
        )

    def test_industry_picker_is_rendered_inside_onboarding(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('onboarding_hub'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="industryPicker"')
        self.assertContains(response, 'data-open-industry')
        self.assertContains(response, 'Doanh nghiệp của bạn thuộc lĩnh vực nào?')
        self.assertContains(response, 'data-industry="restaurant"')
        self.assertTrue(response.context['can_manage'])

    def test_industry_step_no_longer_navigates_to_intent_studio(self):
        step = build_checklist(self.company)['steps'][0]

        self.assertEqual(step['inline_action'], 'industry')
        self.assertEqual(step['cta_url'], '#industry-picker')

    def test_inline_api_selection_updates_checklist(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse('api_intent_apply_pack'),
            data=json.dumps({'slug': 'restaurant', 'starter': True}),
            content_type='application/json',
        )
        self.company.refresh_from_db()
        checklist = build_checklist(self.company)
        bot = BotConfig.objects.get(owner=self.user, channel='web')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.company.industry, 'restaurant')
        self.assertTrue(checklist['steps'][0]['done'])
        self.assertTrue(checklist['steps'][1]['done'])
        self.assertEqual(checklist['next_step']['key'], 'knowledge')
        # Persona xưng bằng tên chủ tài khoản khi bộ intent chưa gắn Page nào.
        self.assertTrue(bot.prompt)
        self.assertNotIn('{company_name}', bot.prompt)
        self.assertEqual(IntentVersion.objects.filter(owner=self.user).count(), 1)

        owned = CompanyIntent.objects.filter(owner=self.user)
        self.assertTrue(owned.exists())
        self.assertFalse(owned.exclude(status='published').exists())

    def test_starter_pack_does_not_overwrite_existing_prompt_or_republish(self):
        bot = BotConfig.objects.create(
            company=self.company,
            owner=self.user,
            name='Bot Website',
            channel='web',
            prompt='Prompt riêng đã được khách chỉnh.',
        )
        existing = CompanyIntent.objects.create(
            owner=self.user,
            key='existing',
            name='Tình huống đang chạy',
            status=CompanyIntent.STATUS_PUBLISHED,
        )
        existing_draft = CompanyIntent.objects.create(
            owner=self.user,
            key='existing-draft',
            name='Bản nháp riêng chưa duyệt',
            status=CompanyIntent.STATUS_DRAFT,
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse('api_intent_apply_pack'),
            data=json.dumps({'slug': 'restaurant', 'starter': True}),
            content_type='application/json',
        )
        bot.refresh_from_db()
        existing.refresh_from_db()
        existing_draft.refresh_from_db()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(bot.prompt, 'Prompt riêng đã được khách chỉnh.')
        self.assertEqual(existing.status, CompanyIntent.STATUS_PUBLISHED)
        self.assertEqual(existing_draft.status, CompanyIntent.STATUS_DRAFT)
        self.assertEqual(IntentVersion.objects.filter(company=self.company).count(), 0)

    def test_followup_ctas_point_to_the_right_workspaces(self):
        steps = {step['key']: step for step in build_checklist(self.company)['steps']}

        self.assertEqual(steps['test_bot']['cta_url'], reverse('bot_settings') + '#bot-preview')
        self.assertIn('/onboarding-demo/', steps['channel']['cta_url'])
        self.assertIn('connect=1#platformConnections', steps['channel']['cta_url'])

    def test_viewer_sees_read_only_picker(self):
        viewer = get_user_model().objects.create_user(
            username='onboarding-viewer@example.com',
            email='onboarding-viewer@example.com',
            password='test-password',
        )
        UserRole.objects.create(user=viewer, company=self.company, role='viewer')
        self.client.force_login(viewer)

        response = self.client.get(reverse('onboarding_hub'))

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['can_manage'])
        self.assertContains(response, 'Bạn đang ở chế độ chỉ đọc')

    def test_viewer_cannot_mutate_onboarding_or_open_governance_pages(self):
        viewer = get_user_model().objects.create_user(
            username='restricted-viewer@example.com',
            email='restricted-viewer@example.com',
            password='test-password',
        )
        UserRole.objects.create(user=viewer, company=self.company, role='viewer')
        self.client.force_login(viewer)

        dismissed = self.client.post(reverse('onboarding_dismiss'))
        tested = self.client.post(reverse('onboarding_mark_tested'))
        team = self.client.get(reverse('team_hub'))
        audit = self.client.get(reverse('audit_log_hub'))
        self.company.refresh_from_db()

        self.assertEqual(dismissed.status_code, 403)
        self.assertEqual(tested.status_code, 403)
        self.assertEqual(team.status_code, 403)
        self.assertEqual(audit.status_code, 403)
        self.assertFalse((self.company.onboarding_state or {}).get('dismissed'))
        self.assertFalse(build_checklist(self.company)['steps'][3]['done'])

    def test_successful_bot_preview_marks_test_step_for_manager(self):
        bot = BotConfig.objects.create(
            company=self.company,
            name='Bot thử nghiệm',
            channel='web',
            prompt='Bạn là trợ lý của Onboarding Demo.',
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse('api_bot_preview', args=[bot.id]),
            data=json.dumps({'question': 'Bạn có thể giúp gì?'}),
            content_type='application/json',
        )
        self.company.refresh_from_db()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(build_checklist(self.company)['steps'][3]['done'])

    def test_manager_can_view_team_but_cannot_change_workspace_owners(self):
        manager = get_user_model().objects.create_user(
            username='bot-manager@example.com',
            email='bot-manager@example.com',
            password='test-password',
        )
        UserRole.objects.create(user=manager, company=self.company, role='manager')
        self.client.force_login(manager)

        team = self.client.get(reverse('team_hub'))
        permissions = self.client.get(
            reverse('company_permissions', args=[self.company.slug])
        )

        self.assertEqual(team.status_code, 200)
        self.assertNotContains(team, 'Thêm &amp; phân quyền')
        self.assertEqual(permissions.status_code, 302)

    def test_last_workspace_owner_cannot_be_demoted_or_deactivated(self):
        owner_role = UserRole.objects.get(user=self.user, company=self.company)
        self.client.force_login(self.user)

        demoted = self.client.post(
            reverse('company_permissions', args=[self.company.slug]),
            {'action': 'update_role', 'role_id': owner_role.id, 'role': 'viewer'},
        )
        owner_role.refresh_from_db()
        deactivated = self.client.post(
            reverse('company_permissions', args=[self.company.slug]),
            {'action': 'deactivate_role', 'role_id': owner_role.id},
        )
        owner_role.refresh_from_db()

        self.assertEqual(demoted.status_code, 302)
        self.assertEqual(deactivated.status_code, 302)
        self.assertEqual(owner_role.role, 'admin')
        self.assertTrue(owner_role.is_active)

    def test_viewer_preview_does_not_change_test_step(self):
        viewer = get_user_model().objects.create_user(
            username='preview-viewer@example.com',
            email='preview-viewer@example.com',
            password='test-password',
        )
        UserRole.objects.create(user=viewer, company=self.company, role='viewer')
        bot = BotConfig.objects.create(
            company=self.company,
            name='Bot chỉ xem',
            channel='web',
            prompt='Bạn là trợ lý.',
        )
        self.client.force_login(viewer)

        response = self.client.post(
            reverse('api_bot_preview', args=[bot.id]),
            data=json.dumps({'question': 'Xin chào'}),
            content_type='application/json',
        )
        self.company.refresh_from_db()

        self.assertEqual(response.status_code, 200)
        self.assertFalse(build_checklist(self.company)['steps'][3]['done'])


class SuperuserWorkspaceSelectionTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.root = user_model.objects.create_superuser(
            username='root@example.com',
            email='root@example.com',
            password='test-password',
        )
        self.company = Company.objects.create(
            name='Workspace One',
            code='WORKSPACE_ONE',
            slug='workspace-one',
            created_by=self.root,
        )
        self.other_company = Company.objects.create(
            name='Workspace Two',
            code='WORKSPACE_TWO',
            slug='workspace-two',
            created_by=self.root,
        )
        self.client.force_login(self.root)

    def test_single_assigned_workspace_is_not_selected_silently(self):
        """
        Một ``UserRole`` lẻ không được âm thầm thu hẹp phạm vi của quản trị viên.

        Hành vi cũ là tự mở workspace đó. Trên asa.arar.vn, role duy nhất của
        tài khoản quản trị trỏ vào không gian cá nhân rỗng sinh ra lúc đăng
        nhập Google, nên mọi trang có ``@company_required`` hiện trống trong
        khi công ty thật có 1.930 hội thoại — và không có gì trên giao diện
        cho biết vì sao. Giờ mặc định là xem toàn hệ thống; muốn thu hẹp thì
        chọn workspace, và lựa chọn đó hiện ngay trên thanh điều hướng.
        """
        UserRole.objects.create(
            user=self.root,
            company=self.company,
            role='admin',
            created_by=self.root,
        )

        # Trang đọc dữ liệu: vẫn xem được, và xem toàn hệ thống.
        customers = self.client.get(reverse('customer_list'))
        self.assertEqual(customers.status_code, 200)
        self.assertTrue(customers.context['workspace_sees_all'])
        self.assertNotIn('active_company_id', self.client.session)

        # Trang cấu hình theo từng workspace: phải chọn, không đoán hộ.
        studio = self.client.get(reverse('intent_studio'))
        self.assertEqual(studio.status_code, 302)
        self.assertIn(reverse('admin_companies'), studio.url)

    def test_unassigned_superuser_is_sent_to_workspace_picker(self):
        response = self.client.get(reverse('intent_studio'))

        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('admin_companies'), response.url)
        self.assertIn('next=', response.url)

        api_response = self.client.post(
            reverse('api_intent_apply_pack'),
            data=json.dumps({'slug': 'restaurant'}),
            content_type='application/json',
        )
        self.assertEqual(api_response.status_code, 409)
        self.assertEqual(
            api_response.json()['code'],
            'workspace_selection_required',
        )
        self.assertNotIn('chưa thuộc công ty', api_response.json()['error'])

    def test_explicit_selection_scopes_bot_ai_to_one_company(self):
        BotConfig.objects.create(
            company=self.company,
            name='Bot One',
            channel='web',
            prompt='Prompt one',
        )
        BotConfig.objects.create(
            company=self.other_company,
            name='Bot Two',
            channel='facebook',
            prompt='Prompt two',
        )

        selected = self.client.post(
            reverse('admin_select_workspace', args=[self.company.id]),
            {'next': reverse('bot_ai_hub')},
        )
        response = self.client.get(reverse('bot_ai_hub'))

        self.assertRedirects(selected, reverse('bot_ai_hub'), fetch_redirect_response=False)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['company'], self.company)
        self.assertFalse(response.context['sees_all'])
        self.assertEqual(response.context['active_bots'], 1)

    def test_selection_rejects_external_next_url(self):
        response = self.client.post(
            reverse('admin_select_workspace', args=[self.company.id]),
            {'next': 'https://evil.example/steal-session'},
        )

        self.assertRedirects(response, reverse('bot_ai_hub'), fetch_redirect_response=False)

    def test_company_dashboard_selects_workspace_for_superuser(self):
        response = self.client.get(
            reverse('company_dashboard', args=[self.other_company.slug])
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.client.session['active_company_id'],
            str(self.other_company.id),
        )


class EmailFirstWorkspaceTests(TestCase):
    def test_password_login_auto_creates_private_workspace(self):
        from .accounts import create_user_by_email

        user = create_user_by_email(
            'owner@example.com',
            password='test-password',
            first_name='Owner',
        )

        response = self.client.post(
            reverse('login'),
            {'username': user.email, 'password': 'test-password'},
        )
        role = UserRole.objects.select_related('company').get(user=user)

        self.assertRedirects(response, reverse('onboarding_hub'), fetch_redirect_response=False)
        self.assertEqual(role.role, 'admin')
        self.assertTrue(role.is_active)
        self.assertEqual(role.company.code, f'WORKSPACE-{user.pk}')
        self.assertEqual(role.company.contact_email, user.email)
        self.assertTrue(role.company.metadata['auto_provisioned'])
        self.assertEqual(role.company.metadata['source'], 'email_identity')

    def test_existing_session_without_workspace_is_repaired_on_first_product_page(self):
        from .accounts import create_user_by_email

        user = create_user_by_email('session-owner@example.com', password='test-password')
        self.client.force_login(user)

        response = self.client.get(reverse('bot_ai_hub'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['company'].created_by, user)
        self.assertTrue(UserRole.objects.filter(user=user, role='admin', is_active=True).exists())

    def test_disabled_membership_does_not_create_replacement_workspace(self):
        from .accounts import create_user_by_email, ensure_user_workspace

        user = create_user_by_email('disabled-member@example.com')
        company = Company.objects.create(
            name='Disabled Workspace',
            code='DISABLED_WORKSPACE',
            slug='disabled-workspace',
            is_active=False,
        )
        UserRole.objects.create(user=user, company=company, role='admin', is_active=False)

        resolved = ensure_user_workspace(user)

        self.assertIsNone(resolved)
        self.assertEqual(UserRole.objects.filter(user=user).count(), 1)
        self.assertEqual(Company.objects.filter(created_by=user).count(), 0)

    def test_superuser_with_workspace_enters_product_experience(self):
        from .views import _default_login_redirect_url

        root = get_user_model().objects.create_superuser(
            username='product-root@example.com',
            email='product-root@example.com',
            password='test-password',
        )
        company = Company.objects.create(
            name='Root Workspace',
            code='ROOT_WORKSPACE',
            slug='root-workspace',
            created_by=root,
        )
        UserRole.objects.create(user=root, company=company, role='admin')

        self.assertEqual(_default_login_redirect_url(root), reverse('onboarding_hub'))

    def test_system_root_without_workspace_keeps_admin_console(self):
        from .views import _default_login_redirect_url

        root = get_user_model().objects.create_superuser(
            username='system-root@example.com',
            email='system-root@example.com',
            password='test-password',
        )

        self.assertEqual(_default_login_redirect_url(root), reverse('admin_dashboard'))

    def test_login_explains_email_first_setup_without_company_dependency(self):
        response = self.client.get(reverse('login'))

        self.assertContains(response, 'tự tạo không gian riêng từ email')
        self.assertNotContains(response, 'Liên hệ quản trị viên của công ty')
