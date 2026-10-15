from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from core.models import Message
from core.phone_attribution import attribute_phone_captures, classify_asker, contains_phone


def _msg(session, direction, text, minutes_ago, **raw):
    return Message.objects.create(
        session_id=session, direction=direction, type='text', text=text, raw=raw,
        ts=timezone.now() - timedelta(minutes=minutes_ago),
    )


class PhoneAttributionTests(TestCase):
    def test_nhan_dien_so_viet_nam_ke_ca_co_dau_cach(self):
        self.assertTrue(contains_phone('số em 0912 345 678 nhé'))
        self.assertTrue(contains_phone('+84912345678'))
        self.assertFalse(contains_phone('em mổ năm 2023, đau 3 tháng'))

    def test_phan_loai_nguoi_xin(self):
        self.assertEqual(classify_asker({'source': 'facebook-echo'}), 'staff')
        self.assertEqual(classify_asker({'source': 'flowise-bot'}), 'bot')
        self.assertEqual(classify_asker({'source': 'draft-approved', 'draft_was_edited': False}), 'bot')
        self.assertEqual(classify_asker({'source': 'draft-approved', 'draft_was_edited': True}), 'staff')
        self.assertEqual(classify_asker({'source': 'facebook-graph'}), 'unknown')

    def test_lay_cau_xin_gan_nhat_da_gui_truoc_tin_dua_so(self):
        # Bot xin trước, NHÂN VIÊN xin sau cùng -> công của nhân viên.
        _msg('facebook:a', 'out', 'Anh cho em xin SĐT nhé', 30, source='flowise-bot')
        _msg('facebook:a', 'out', 'Dạ anh để lại số điện thoại bên em gọi ạ', 20, source='facebook-echo')
        _msg('facebook:a', 'in', '0912345678', 10)
        # Bot xin -> công của bot.
        _msg('facebook:b', 'out', 'Cho em xin số điện thoại ạ', 20, source='flowise-bot')
        _msg('facebook:b', 'in', 'sdt e 0987 654 321', 10)
        # Không ai xin -> khách tự đưa; câu xin SAU tin đưa số không tính.
        _msg('facebook:c', 'in', 'Gọi cho chị 0333336834', 10)
        _msg('facebook:c', 'out', 'Dạ em gọi lại số điện thoại chị nhé', 5, source='facebook-echo')
        # Phiên không có số: không tính.
        _msg('facebook:d', 'in', 'Em đau gối 3 tháng', 10)

        counts = attribute_phone_captures(
            ['facebook:a', 'facebook:b', 'facebook:c', 'facebook:d'],
            window_start=timezone.now() - timedelta(days=1),
        )

        self.assertEqual(counts, {'staff': 1, 'bot': 1, 'self': 1, 'unknown': 0})

    def test_ngoai_ky_va_cau_xin_qua_cu_khong_tinh(self):
        _msg('facebook:e', 'out', 'Cho em xin SĐT ạ', 60 * 24 * 10, source='facebook-echo')
        _msg('facebook:e', 'in', '0912345678', 10)
        _msg('facebook:f', 'in', '0912345679', 60 * 24 * 3)

        counts = attribute_phone_captures(
            ['facebook:e', 'facebook:f'],
            window_start=timezone.now() - timedelta(days=1),
        )

        # e: câu xin cũ hơn 7 ngày -> coi như tự đưa; f: ngoài kỳ.
        self.assertEqual(counts, {'staff': 0, 'bot': 0, 'self': 1, 'unknown': 0})


class KpiDashboardPhonePanelTests(TestCase):
    def test_trang_kpi_hien_panel_ai_xin_sdt(self):
        from django.contrib.auth.models import User

        from core.models import Conversation

        Conversation.objects.create(session_id='facebook:kpi-panel', channel='facebook', user_id='kpi-panel')
        _msg('facebook:kpi-panel', 'out', 'Cho em xin số điện thoại ạ', 20, source='facebook-echo')
        _msg('facebook:kpi-panel', 'in', '0912345678', 10)
        admin = User.objects.create_superuser('kpi-admin', 'kpi@example.com', 'x-test-only-pass')
        self.client.force_login(admin)

        response = self.client.get('/kpi-dashboard/?days=7')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Ai xin được SĐT')
        rows = {row['key']: row for row in response.context['phone_attribution']}
        self.assertEqual(rows['staff']['count'], '1')
        self.assertEqual(rows['staff']['pct'], '100,0%')
