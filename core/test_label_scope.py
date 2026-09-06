"""
Nhãn phân loại nhu cầu phải nằm trong phạm vi từng công ty.

``Label`` có khoá ngoại tới Company đúng vì mỗi ngành một bộ nhãn khác nhau,
nhưng phần lớn chỗ truy vấn lại quên lọc. Hậu quả thấy được ngoài đời: một
trung tâm phục hồi chức năng bị gán nhu cầu "sửa chữa" — nhãn của cửa hàng
điện thoại ở tenant khác.
"""
from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.utils import timezone

from core.admin_models import Company, UserRole
from core.models import Conversation, Label, Message
from core.views import _extract_customer_needs


class LabelCompanyScopeTests(TestCase):
    def setUp(self):
        self.clinic = Company.objects.create(name='IRCVN', code='IRC-LBL', slug='irc-lbl')
        self.shop = Company.objects.create(name='Điện Thoại Việt', code='DTV-LBL', slug='dtv-lbl')

        Label.objects.create(
            company=self.clinic,
            name='phục hồi chức năng',
            keywords=['phục hồi', 'tập phục hồi', 'vật lý trị liệu'],
            is_active=True,
            priority=10,
        )
        Label.objects.create(
            company=self.shop,
            name='sửa chữa',
            keywords=['sửa', 'sửa chữa', 'hỏng', 'lỗi'],
            is_active=True,
            priority=10,
        )

        self.conversation = Conversation.objects.create(
            company=self.clinic,
            session_id='facebook:benh-nhan',
            channel='facebook',
            user_id='benh-nhan',
            mode='human',
        )

    def _messages(self, text):
        return [
            Message(
                session_id=self.conversation.session_id,
                direction='in',
                type='text',
                text=text,
                ts=timezone.now(),
            )
        ]

    def test_needs_use_only_own_company_labels(self):
        needs = _extract_customer_needs(
            self._messages('Em đứt dây chằng, muốn tập phục hồi ạ'),
            company=self.clinic,
        )
        self.assertEqual(needs, 'phục hồi chức năng')

    def test_other_company_label_never_matches(self):
        """Câu có từ "sửa" nhưng nhãn "sửa chữa" thuộc tenant khác."""
        needs = _extract_customer_needs(
            self._messages('Chân em bị lỗi dáng đi, có sửa được không ạ'),
            company=self.clinic,
        )
        self.assertNotEqual(needs, 'sửa chữa')
        self.assertNotIn('sửa chữa', needs)

    def test_shop_still_matches_its_own_label(self):
        needs = _extract_customer_needs(
            self._messages('Máy em bị hỏng, cần sửa chữa'),
            company=self.shop,
        )
        self.assertEqual(needs, 'sửa chữa')


class LabelApiScopeTests(TestCase):
    def setUp(self):
        self.clinic = Company.objects.create(name='IRCVN', code='IRC-API-LBL', slug='irc-api-lbl')
        self.shop = Company.objects.create(name='Điện Thoại Việt', code='DTV-API-LBL', slug='dtv-api-lbl')

        self.clinic_label = Label.objects.create(
            company=self.clinic, name='phục hồi chức năng', keywords=['phục hồi'], is_active=True,
        )
        self.shop_label = Label.objects.create(
            company=self.shop, name='sửa chữa', keywords=['sửa'], is_active=True,
        )

        self.user = User.objects.create_user('clinic@example.com', 'clinic@example.com', 'pw-test-12345')
        UserRole.objects.create(user=self.user, company=self.clinic, role='admin')

        self.client = Client()
        self.client.force_login(self.user)

    def test_labels_api_hides_other_company_labels(self):
        response = self.client.get('/api_dashboard/labels/')

        self.assertEqual(response.status_code, 200)
        names = [item['name'] for item in response.json()['labels']]
        self.assertIn('phục hồi chức năng', names)
        self.assertNotIn('sửa chữa', names)

    def test_cannot_update_label_of_another_company(self):
        response = self.client.post(
            f'/company/{self.clinic.slug}/permissions/',
            {
                'action': 'update_label',
                'label_id': str(self.shop_label.id),
                'label_name': 'bị đổi tên',
                'label_keywords': 'x',
                'label_priority': '0',
            },
        )

        self.assertEqual(response.status_code, 302)
        self.shop_label.refresh_from_db()
        self.assertEqual(self.shop_label.name, 'sửa chữa')

    def test_cannot_delete_label_of_another_company(self):
        self.client.post(
            f'/company/{self.clinic.slug}/permissions/',
            {'action': 'delete_label', 'label_id': str(self.shop_label.id)},
        )

        self.assertTrue(Label.objects.filter(id=self.shop_label.id).exists())

    def test_new_label_belongs_to_the_company_being_edited(self):
        self.client.post(
            f'/company/{self.clinic.slug}/permissions/',
            {
                'action': 'add_label',
                'label_name': 'đặt lịch khám',
                'label_keywords': 'đặt lịch, hẹn khám',
                'label_priority': '5',
            },
        )

        label = Label.objects.get(name='đặt lịch khám')
        self.assertEqual(label.company, self.clinic)
