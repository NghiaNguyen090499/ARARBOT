"""
Tóm tắt lịch sử khách hàng (core/customer_summary.py).

Lượt gọi mô hình được giả lập ở ``customer_summary._summarize_chunk``; test kiểm
phần hệ thống tự làm: con trỏ cuốn chiếu, chia đoạn, giữ bản cũ khi lỗi, lưu
phiên bản, phạm vi công ty khi hiển thị.
"""
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from . import customer_summary
from .admin_models import Company
from .customer_summary import _clean, display, summarize_customer
from .models import Conversation, Customer, CustomerSummarySnapshot, Message
from .sales_models import SalesCustomer
from .test_sales import SalesTenantFixture


def _summary(overview='Khách đứt dây chằng, hỏi giá phục hồi.', readiness='trung_binh'):
    return _clean({
        'overview': overview, 'situation': 'Mổ ACL 2 tuần trước', 'advised': 'Tư vấn báo phí khám 600.000đ',
        'concerns': ['Ở xa'], 'commitments': [], 'next_step': 'Gọi hỏi lịch rảnh', 'readiness': readiness,
        'readiness_reason': 'Hỏi giá cụ thể',
    })


class CleanAndDisplayTests(SimpleTestCase):
    def test_clean_caps_lists_and_rejects_unknown_readiness(self):
        data = _clean({'overview': 'x', 'concerns': [str(i) for i in range(9)], 'readiness': 'rất cao'})
        self.assertEqual(len(data['concerns']), customer_summary.MAX_LIST_ITEMS)
        self.assertEqual(data['readiness'], 'chua_ro')

    def test_display_uses_industry_label_and_skips_empty_rows(self):
        shown = display(_summary(), 'healthcare')
        labels = [r['label'] for r in shown['rows']]
        self.assertEqual(labels, ['Tình trạng', 'Đã được tư vấn', 'Còn băn khoăn'])
        self.assertEqual(shown['rows'][2]['entries'], ['Ở xa'])
        self.assertEqual(shown['rows'][0]['text'], 'Mổ ACL 2 tuần trước')
        self.assertEqual(shown['readiness_label'], 'Đang cân nhắc')
        self.assertIsNone(display({}, 'healthcare'))


class SummarizeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(name='IRC', code='IRC-S', industry='healthcare')

    def setUp(self):
        self.conv = Conversation.objects.create(company=self.company, session_id='s1', channel='facebook', user_id='u')
        self.customer = Customer.objects.create(company=self.company, conversation=self.conv, needs_latest='Giá?')
        self.t0 = timezone.now() - timedelta(days=3)

    def _msgs(self, n, start=0, direction='in'):
        for i in range(n):
            Message.objects.create(
                company=self.company, session_id='s1', direction=direction if i % 2 == 0 else 'out',
                text=f'tin {start + i}', ts=self.t0 + timedelta(minutes=start + i),
            )

    def _run(self, fake=None, **kw):
        calls = []

        def default(previous, lines, company, industry):
            calls.append((previous, list(lines)))
            return _summary(overview=f'bản {len(calls)}')
        with patch.object(customer_summary, '_llm_available', return_value=True), \
                patch.object(customer_summary, '_summarize_chunk', side_effect=fake or default):
            status = summarize_customer(Customer.objects.get(pk=self.customer.pk), **kw)
        return status, calls

    def test_short_conversations_are_not_worth_a_call(self):
        self._msgs(2)
        status, calls = self._run()
        self.assertEqual(status, 'too_short')
        self.assertEqual(calls, [])

    def test_first_run_saves_summary_cursor_and_snapshot_without_touching_updated_at(self):
        self._msgs(5)
        before = Customer.objects.get(pk=self.customer.pk).updated_at
        status, calls = self._run()
        self.assertEqual(status, 'updated')
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], {})  # lần đầu: chưa có bản cũ
        self.assertTrue(calls[0][1][0].endswith('Khách: tin 0'))
        c = Customer.objects.get(pk=self.customer.pk)
        self.assertEqual(c.history_summary['overview'], 'bản 1')
        self.assertEqual(c.history_summary_messages, 5)
        self.assertEqual(c.history_summary_until, self.t0 + timedelta(minutes=4))
        self.assertEqual(c.updated_at, before)
        self.assertEqual(CustomerSummarySnapshot.objects.filter(customer=c).count(), 1)

    def test_rolling_update_sends_only_new_messages_with_the_previous_summary(self):
        self._msgs(5)
        self._run()
        status, calls = self._run()
        self.assertEqual((status, calls), ('up_to_date', []))

        self._msgs(2, start=10)
        status, calls = self._run()
        self.assertEqual(status, 'updated')
        previous, lines = calls[0]
        self.assertEqual(previous['overview'], 'bản 1')
        self.assertEqual(len(lines), 2)
        self.assertEqual(Customer.objects.get(pk=self.customer.pk).history_summary_messages, 7)

    def test_long_history_is_read_in_chronological_chunks(self):
        self._msgs(customer_summary.CHUNK_MAX_MESSAGES * 2 + 5)
        status, calls = self._run()
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[1][0]['overview'], 'bản 1')  # đoạn sau nhận bản của đoạn trước
        self.assertTrue(calls[0][1][0].endswith('tin 0'))
        self.assertEqual(CustomerSummarySnapshot.objects.count(), 3)

    def test_chunk_cap_leaves_the_rest_for_the_next_run(self):
        self._msgs(customer_summary.CHUNK_MAX_MESSAGES * 3)
        with patch.object(customer_summary, 'MAX_CHUNKS_PER_RUN', 2):
            _, calls = self._run()
        self.assertEqual(len(calls), 2)
        _, calls = self._run()
        self.assertEqual(len(calls), 1)  # chạy tiếp từ con trỏ, không làm lại

    def test_failure_keeps_the_old_summary_and_cursor(self):
        self._msgs(5)
        self._run()
        self._msgs(2, start=10)
        status, _ = self._run(fake=lambda *a: None)
        self.assertEqual(status, 'error')
        c = Customer.objects.get(pk=self.customer.pk)
        self.assertEqual(c.history_summary['overview'], 'bản 1')
        self.assertEqual(c.history_summary_messages, 5)

    def test_force_rewrites_from_the_beginning(self):
        self._msgs(5)
        self._run()
        _, calls = self._run(force=True)
        self.assertEqual(calls[0][0], {})
        self.assertEqual(len(calls[0][1]), 5)

    def test_prompt_carries_the_rules_the_current_time_and_the_industry_guide(self):
        with patch('core.profile_extraction.call_openai_json', return_value=None) as call:
            customer_summary._summarize_chunk({}, ['[01/10 09:00] Khách: đau gối'], 'IRC', 'healthcare')
        system, user = call.call_args.args[0], call.call_args.args[1]
        self.assertIn('Chỉ ghi điều có trong tin nhắn', system)
        self.assertIn('ghi ai nói', system)
        self.assertIn('KHÔNG ghi chuyện đi lại', system)
        self.assertTrue(user.startswith('THỜI ĐIỂM HIỆN TẠI:'))

    def test_command_dry_run_counts_without_calling(self):
        self._msgs(5)
        out = StringIO()
        with patch.object(customer_summary, '_summarize_chunk') as llm:
            call_command('summarize_customers', '--company', 'IRC-S', '--dry-run', stdout=out)
        llm.assert_not_called()
        self.assertIn('1 đủ dài để tóm tắt', out.getvalue())

    def test_extraction_task_summarizes_the_customer(self):
        from . import tasks
        with patch('core.profile_extraction.extract_profile', return_value={'backend': 'openai'}), \
                patch('core.customer_ingest.apply_profile', return_value=(self.customer, None, None)), \
                patch('core.need_topics.classify_customer_safely'), \
                patch.object(customer_summary, 'summarize_customer_safely') as summarize:
            tasks.extract_customer_profile_task.run('s1')
        summarize.assert_called_once_with(self.customer)


class SummaryPagesTests(SalesTenantFixture):
    def setUp(self):
        conv = Conversation.objects.create(company=self.company_a, session_id='p1', channel='facebook', user_id='p')
        self.profile = Customer.objects.create(
            company=self.company_a, conversation=conv, phone=self.customer_a.phone,
            history_summary=_summary(overview='Khách Alpha cần phục hồi sau mổ.', readiness='cao'),
            history_summary_messages=12,
        )
        conv_b = Conversation.objects.create(company=self.company_b, session_id='p2', channel='facebook', user_id='q')
        Customer.objects.create(
            company=self.company_b, conversation=conv_b, phone=self.customer_b.phone,
            history_summary=_summary(overview='Bí mật của Beta.'),
        )

    def test_conversation_profile_page_shows_the_summary(self):
        r = self.client_for(self.sale_a).get(reverse('customer_detail', args=[self.profile.pk]))
        self.assertContains(r, 'Khách Alpha cần phục hồi sau mổ.')
        self.assertContains(r, 'Sẵn sàng cao')
        self.assertContains(r, 'từ 12 tin nhắn')
        # Dòng văn bản phải in ra nội dung, không phải bộ (khoá, giá trị) của dict.
        self.assertContains(r, 'Mổ ACL 2 tuần trước')
        self.assertContains(r, '<li>Ở xa</li>', html=False)
        self.assertNotContains(r, "('label'")

    def test_sales_pages_find_the_profile_by_phone_within_the_company(self):
        r = self.client_for(self.sale_a).get(reverse('sales_customer_detail', args=[self.customer_a.pk]))
        self.assertContains(r, 'Khách Alpha cần phục hồi sau mổ.')
        self.assertNotContains(r, 'Bí mật của Beta')
        r = self.client_for(self.sale_a).get(reverse('sales_lead_detail', args=[self.lead_a.pk]))
        self.assertContains(r, 'Gọi hỏi lịch rảnh')

    def test_call_queue_shows_overview_and_readiness(self):
        r = self.client_for(self.sale_a).get(reverse('sales_dashboard'))
        self.assertContains(r, 'crm-overview')
        self.assertContains(r, 'Sẵn sàng cao')

    def test_missing_summary_explains_itself(self):
        SalesCustomer.objects.filter(pk=self.customer_a.pk).update(phone='0999999999')
        r = self.client_for(self.sale_a).get(reverse('sales_customer_detail', args=[self.customer_a.pk]))
        self.assertContains(r, 'Chưa tìm thấy hội thoại của khách này')
