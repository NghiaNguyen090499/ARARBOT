from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase

from core.admin_models import Company
from core.kpi import analyze_bot_collection_asks, bot_reply_asks_for_need, bot_reply_asks_for_phone
from core.models import Conversation, ConversationKPIEvent, Message


class IndustryAskPhraseTests(SimpleTestCase):
    """Ca thật IRC 15/10: 90/134 lần "bỏ sót nhu cầu" là bot CÓ hỏi về chấn thương."""

    def test_healthcare_nhan_cau_hoi_ve_ca_benh(self):
        for reply in (
            'Dạ chi phí mỗi người khác nhau. Mình đang gặp chấn thương gì và tình trạng ra sao ạ?',
            'Anh/chị đang gặp tình trạng hoặc chấn thương nào ạ?',
            'Dạ mình mổ bao lâu rồi ạ?',
            'Hiện mình đau ở đâu ạ?',
            'Anh bị gì vậy ạ?',
            'Từ khi gặp tình trạng này, anh/chị đang tự tập ở nhà hay đã được điều trị bài bản chưa ạ?',
            'I have noted that. What condition or injury are you experiencing?',
        ):
            self.assertTrue(bot_reply_asks_for_need(reply, 'healthcare'), reply)

    def test_healthcare_khong_tinh_anh_chi_can_kham(self):
        reply = 'Dạ anh/chị cần khám lượng giá trực tiếp mới báo chính xác ạ.'
        self.assertFalse(bot_reply_asks_for_need(reply, 'healthcare'))
        # Bộ mặc định (shop điện thoại) vẫn như cũ.
        self.assertTrue(bot_reply_asks_for_need(reply))

    def test_ranh_gioi_tu(self):
        self.assertFalse(bot_reply_asks_for_need('Em bị giãn dây chằng ạ', 'healthcare'))

    def test_healthcare_sdt_bo_lien_he_lai_va_iphone(self):
        self.assertTrue(bot_reply_asks_for_phone('Cho em xin SĐT để bên em gọi ạ', 'healthcare'))
        self.assertTrue(bot_reply_asks_for_phone('mình để lại số điện thoại nhé', 'healthcare'))
        self.assertFalse(bot_reply_asks_for_phone('Tư vấn viên sẽ liên hệ lại mình sớm ạ', 'healthcare'))
        self.assertFalse(bot_reply_asks_for_phone('Bên em có iPhone 15', 'healthcare'))
        # Bộ mặc định giữ nguyên hành vi cũ.
        self.assertTrue(bot_reply_asks_for_phone('Tư vấn viên sẽ liên hệ lại mình sớm ạ'))

    def test_nganh_khong_co_bo_rieng_dung_bo_mac_dinh(self):
        self.assertTrue(bot_reply_asks_for_need('Anh quan tâm máy nào ạ?', 'restaurant'))


class AnalyzeCollectionAsksTests(TestCase):
    def _conversation(self, industry):
        company = Company.objects.create(name=f'Co {industry}', code=f'co-{industry or "none"}', industry=industry)
        conversation = Conversation.objects.create(
            session_id=f'facebook:kpi-{industry or "none"}', channel='facebook',
            user_id='u', mode='bot', company=company,
        )
        for text in ('Chào em', 'Tư vấn giúp mình'):
            Message.objects.create(session_id=conversation.session_id, direction='in', type='text', text=text, raw={})
        return conversation

    def test_healthcare_hoi_chan_thuong_la_da_hoi_nhu_cau(self):
        conversation = self._conversation('healthcare')

        analyze_bot_collection_asks(
            session_id=conversation.session_id,
            response_text='Dạ mình đang gặp chấn thương gì ạ?',
        )

        types = set(ConversationKPIEvent.objects.filter(session_id=conversation.session_id).values_list('event_type', flat=True))
        self.assertIn('need_asked', types)
        self.assertNotIn('need_ask_missed', types)


class KpiMissRateFormulaTests(TestCase):
    def test_mau_so_la_so_lan_nen_hoi_khong_cong_trung_lan_bo_sot(self):
        conversation = Conversation.objects.create(session_id='facebook:kpi-formula', channel='facebook', user_id='u')
        # Lượt 1 bỏ sót (ghi cả should_ask lẫn ask_missed), lượt 2 có hỏi.
        for event_type in ('need_should_ask', 'need_ask_missed', 'need_should_ask', 'need_asked'):
            ConversationKPIEvent.objects.create(
                conversation=conversation, session_id=conversation.session_id, event_type=event_type,
            )
        admin = User.objects.create_superuser('kpi-formula', 'f@example.com', 'x-test-only-pass')
        self.client.force_login(admin)

        response = self.client.get('/kpi-dashboard/?days=7')

        kpi12 = next(item for item in response.context['kpis'] if item['number'] == 12)
        self.assertEqual(kpi12['value'], '50,0%')
        self.assertEqual(kpi12['meta'], '1/2 cơ hội cần hỏi')


class NeedBeforePhoneTests(TestCase):
    """Bot IRC chỉ xin SĐT sau khi khai thác xong: lượt xin số không còn là cơ hội hỏi nhu cầu."""

    def _conversation(self, industry, code):
        company = Company.objects.create(name=f'Co {code}', code=code, industry=industry)
        conversation = Conversation.objects.create(
            session_id=f'facebook:{code}', channel='facebook', user_id='u', mode='bot', company=company,
        )
        for text in ('Chào em', 'Em đau gối'):
            Message.objects.create(session_id=conversation.session_id, direction='in', type='text', text=text, raw={})
        return conversation

    def _types(self, conversation):
        return sorted(ConversationKPIEvent.objects.filter(session_id=conversation.session_id).values_list('event_type', flat=True))

    def test_healthcare_luot_xin_sdt_khong_tinh_bo_sot_nhu_cau(self):
        conversation = self._conversation('healthcare', 'nbp-hc')

        analyze_bot_collection_asks(
            session_id=conversation.session_id,
            response_text='Anh/chị để lại SĐT để bên em hỗ trợ nhanh hơn được không ạ?',
        )

        types = self._types(conversation)
        self.assertNotIn('need_should_ask', types)
        self.assertNotIn('need_ask_missed', types)
        self.assertIn('phone_asked', types)

    def test_healthcare_luot_xac_nhan_vua_nhan_so_khong_tinh_bo_sot(self):
        conversation = self._conversation('healthcare', 'nbp-confirm')

        analyze_bot_collection_asks(
            session_id=conversation.session_id,
            response_text='Dạ em cảm ơn ạ. Em đã ghi nhận thông tin của anh/chị - 0912 345 678 rồi ạ.',
        )

        self.assertNotIn('need_ask_missed', self._types(conversation))

    def test_bot_dua_zalo_trung_tam_khong_phai_khach_da_co_so(self):
        from core.kpi import need_ask_not_due

        reply = 'Anh/chị có thể liên hệ Zalo https://zalo.me/0961239797 ạ. Em ghi nhận câu hỏi của mình.'
        self.assertFalse(need_ask_not_due(industry='healthcare', response_text=reply, phone_known=False))

    def test_nganh_khac_giu_nguyen_luat_cu(self):
        conversation = self._conversation('', 'nbp-default')

        analyze_bot_collection_asks(
            session_id=conversation.session_id,
            response_text='Anh để lại SĐT giúp em nhé',
        )

        self.assertIn('need_ask_missed', self._types(conversation))


class RecomputeCollectionAskEventsTests(TestCase):
    def test_cham_lai_theo_luat_moi_va_chay_thu_khong_ghi(self):
        from datetime import timedelta
        from io import StringIO

        from django.core.management import call_command
        from django.utils import timezone

        from core.models import FlowiseLog

        company = Company.objects.create(name='IRC test', code='irc-recompute', industry='healthcare')
        conversation = Conversation.objects.create(
            session_id='facebook:recompute', channel='facebook', user_id='u', company=company,
        )
        t0 = timezone.now() - timedelta(hours=2)

        def turn(minutes, reply, types):
            at = t0 + timedelta(minutes=minutes)
            log = FlowiseLog.objects.create(session_id=conversation.session_id, question='q', response_text=reply)
            FlowiseLog.objects.filter(id=log.id).update(created_at=at - timedelta(seconds=1))
            for event_type in types:
                ConversationKPIEvent.objects.create(
                    conversation=conversation, session_id=conversation.session_id,
                    event_type=event_type, source='flowise_log', created_at=at,
                )

        # 1) Bộ từ cũ không nhận "chấn thương gì" -> bị ghi bỏ sót; luật mới: đã hỏi.
        turn(0, 'Mình đang gặp chấn thương gì ạ?', ['need_should_ask', 'need_ask_missed'])
        # 2) Lượt xin SĐT -> không còn là cơ hội hỏi nhu cầu.
        turn(10, 'Anh/chị để lại SĐT giúp em nhé?', ['need_should_ask', 'need_ask_missed', 'phone_asked'])
        # 3) "anh/chị cần khám" từng bị tính là đã hỏi -> xoá.
        turn(20, 'Dạ anh/chị cần khám lượng giá trực tiếp ạ.', ['need_asked'])
        # 4) Bỏ sót thật vẫn là bỏ sót.
        turn(30, 'Dạ IRC ở Cầu Giấy ạ.', ['need_should_ask', 'need_ask_missed'])

        def counts():
            return sorted(
                ConversationKPIEvent.objects.filter(session_id=conversation.session_id, event_type__startswith='need')
                .values_list('event_type', flat=True)
            )

        original = counts()
        call_command('recompute_collection_ask_events', company='irc-recompute', days=1, stdout=StringIO())
        self.assertEqual(counts(), original)

        out = StringIO()
        call_command('recompute_collection_ask_events', company='irc-recompute', days=1, apply=True, stdout=out)

        self.assertEqual(counts(), sorted([
            'need_should_ask', 'need_asked',          # lượt 1
            'need_should_ask', 'need_ask_missed',     # lượt 4
        ]))
        self.assertIn('[need] sau: should_ask=2 asked=1 missed=1 → bỏ sót 50.0%', out.getvalue())
        # Sự kiện SĐT của lượt 2 vẫn còn.
        self.assertTrue(ConversationKPIEvent.objects.filter(session_id=conversation.session_id, event_type='phone_asked').exists())
