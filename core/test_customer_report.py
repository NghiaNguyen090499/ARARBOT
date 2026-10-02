"""
Báo cáo khách hàng theo kỳ (/sales/report/) và các chỉnh sửa đi kèm ở trang
Khách hàng / Bảng Sales.

Câu mẫu trong test phân loại lấy nguyên văn từ nhu cầu khách IRC trên ASA —
phân loại sai những câu này là sai đúng chỗ người đọc báo cáo nhìn vào.
"""
from datetime import date, timedelta

from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone

from .admin_models import Company
from .customer_report import (
    BODY_REGIONS, HEALTHCARE_TOPICS, Period, classify_need, classify_region,
    resolve_period,
)
from .models import Conversation, Customer, Message
from .sales_models import SalesCustomer, SalesLead
from .test_sales import SalesTenantFixture


class NeedClassificationTests(SimpleTestCase):
    def assertTopic(self, text, code):
        self.assertEqual(classify_need(text, HEALTHCARE_TOPICS), code, text)

    def test_price_questions(self):
        self.assertTopic('Giá dịch vụ phục hồi chức năng là bao nhiêu?', 'price')
        self.assertTopic('Giá phục hồi chấn thương đứt gân Achillies là bao nhiêu?', 'price')
        self.assertTopic('Khách hàng muốn biết về chi phí dịch vụ.', 'price')

    def test_discount_is_not_counted_as_a_price_question(self):
        # "giảm giá" chứa "giá": ưu đãi phải đứng trước.
        self.assertTopic('Giảm giá bao nhiêu cho gói điều trị?', 'promo')
        self.assertTopic('Hi, mình muốn hỏi bên mình có hỗ trợ bảo hiểm cho bảo hiểm tư nhân ko ạ', 'promo')

    def test_booking_wins_over_everything_else(self):
        self.assertTopic('Tôi có thể đăng ký lịch hẹn như thế nào?', 'booking')
        self.assertTopic('Mình đki khám đầu gối ạ', 'booking')
        self.assertTopic('Nhờ bạn lên lịch hẹn giúp mình', 'booking')

    def test_location_including_unaccented_typing(self):
        self.assertTopic('1. Địa chỉ của trung tâm ở đâu?', 'location')
        self.assertTopic('TTam o dau vay e', 'location')
        self.assertTopic('Thời gian làm việc của trung tâm vào thứ 7 là bao lâu?', 'location')

    def test_recovery_time_and_remote(self):
        self.assertTopic('Phục hồi sau phẫu thuật dây chằng mất bao lâu?', 'recovery_time')
        self.assertTopic('Trung tâm có chương trình tập luyện tại nhà không?', 'remote')
        self.assertTopic('Có dạy online k ạ', 'remote')

    def test_services_and_condition(self):
        self.assertTopic('Bác sĩ có thể điều trị chấn thương nào?', 'services')
        self.assertTopic('Hãy giới thiệu về dịch vụ tại IRC?', 'services')
        self.assertTopic('Chị bị đửt day chẳng chéo trước ạ', 'condition')
        self.assertTopic('cho mình hỏi', 'other')

    def test_word_gia_inside_other_words_is_not_price(self):
        self.assertTopic('Con tôi tham gia đá bóng bị đau', 'condition')


class BodyRegionTests(SimpleTestCase):
    def test_knee_needs_the_accent_to_tell_goi_from_package(self):
        self.assertEqual(classify_region('Mình bị thoái hóa sụm gối', BODY_REGIONS), 'knee')
        self.assertEqual(classify_region('Mình mới mổ nối dây chằng chéo trước', BODY_REGIONS), 'knee')
        # "gói điều trị" không phải khớp gối.
        self.assertIsNone(classify_region('Giảm giá bao nhiêu cho gói điều trị?', BODY_REGIONS))

    def test_other_regions(self):
        self.assertEqual(classify_region('Mình tháo bột đứt bán phần gân achine', BODY_REGIONS), 'ankle')
        self.assertEqual(classify_region('E bị thoái hóa cột sống đi k đc', BODY_REGIONS), 'back')
        self.assertEqual(classify_region('Đau vai gáy thì IRC chữa được không?', BODY_REGIONS), 'shoulder_neck')
        self.assertIsNone(classify_region('Có vài câu muốn hỏi', BODY_REGIONS))
        # "không" chứa "hông" — không được tính là vùng hông.
        self.assertIsNone(classify_region('Trung tâm có làm thứ 7 không?', BODY_REGIONS))
        self.assertEqual(classify_region('Toi bi dau hông khi chay', BODY_REGIONS), 'hip_thigh')


class PeriodTests(SimpleTestCase):
    today = date(2026, 10, 2)

    def test_default_is_last_30_days_including_today(self):
        p = resolve_period({}, today=self.today)
        self.assertEqual((p.start, p.end, p.days), (date(2026, 9, 3), self.today, 30))

    def test_last_month(self):
        p = resolve_period({'period': 'last_month'}, today=self.today)
        self.assertEqual((p.start, p.end), (date(2026, 9, 1), date(2026, 9, 30)))

    def test_custom_swaps_reversed_dates_and_falls_back_when_invalid(self):
        p = resolve_period({'period': 'custom', 'date_from': '2026-09-30', 'date_to': '2026-09-01'}, today=self.today)
        self.assertEqual((p.start, p.end), (date(2026, 9, 1), date(2026, 9, 30)))
        p = resolve_period({'period': 'custom', 'date_from': 'xx'}, today=self.today)
        self.assertEqual(p.code, '30d')

    def test_previous_period_has_the_same_length(self):
        p = Period('custom', date(2026, 9, 1), date(2026, 9, 30)).previous()
        self.assertEqual((p.start, p.end), (date(2026, 8, 2), date(2026, 8, 31)))


class SalesReportViewTests(SalesTenantFixture):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.company_a.industry = 'healthcare'
        cls.company_a.save(update_fields=['industry'])
        now = timezone.now()
        cls.a_people = [
            cls._person(cls.company_a, 'a1', 'Lan', '0911111111', 'Giá khám và phục hồi tại IRC là bao nhiêu?', now - timedelta(days=2)),
            cls._person(cls.company_a, 'a2', 'Hùng', '', 'Mình bị đau gối khi chạy', now - timedelta(days=3)),
            cls._person(cls.company_a, 'a3', '=HYPERLINK("x")', '0922222222', 'Địa chỉ ở đâu?', now - timedelta(days=4)),
            # Ngoài kỳ 30 ngày: không được tính.
            cls._person(cls.company_a, 'a4', 'Cũ', '0933333333', 'Giá?', now - timedelta(days=60)),
        ]
        cls._person(cls.company_b, 'b1', 'Khách Beta riêng', '0944444444', 'Giá iPhone?', now - timedelta(days=1))
        Message.objects.create(company=cls.company_a, session_id='a1', direction='in', text='hi', ts=now - timedelta(days=2))

    @staticmethod
    def _person(company, sid, name, phone, need, created):
        conv = Conversation.objects.create(company=company, session_id=sid, channel='facebook', user_id=sid)
        Conversation.objects.filter(pk=conv.pk).update(created_at=created)
        conv.refresh_from_db()
        return Customer.objects.create(
            company=company, conversation=conv, name=name, phone=phone, needs_latest=need,
        )

    def test_counts_only_the_cohort_of_this_company_and_period(self):
        r = self.client_for(self.sale_a).get(reverse('sales_report'))
        self.assertEqual(r.status_code, 200)
        kpis = r.context['kpis']
        self.assertEqual(kpis['people'], 3)
        self.assertEqual(kpis['phone'], 2)
        self.assertNotContains(r, 'Khách Beta riêng')
        self.assertContains(r, 'Vùng chấn thương')  # healthcare có biểu đồ vùng cơ thể

    def test_explains_why_the_last_funnel_steps_are_zero(self):
        r = self.client_for(self.sale_a).get(reverse('sales_report'))
        self.assertTrue(r.context['pipeline_unused'])
        self.assertContains(r, 'chưa ai ghi nhận cuộc gọi')

    def test_contacted_lead_counts_through_the_phone_match(self):
        sc = SalesCustomer.objects.filter(phone='0911111111').first() or SalesCustomer.objects.create(
            company=self.company_a, phone='0911111111', name='Lan')
        SalesLead.objects.create(company=self.company_a, customer=sc, need_type='inquiry', status='contacted')
        r = self.client_for(self.sale_a).get(reverse('sales_report'))
        self.assertEqual(r.context['kpis']['contacted'], 1)
        self.assertFalse(r.context['pipeline_unused'])

    def test_csv_is_scoped_and_neutralises_formulas(self):
        r = self.client_for(self.sale_a).get(reverse('sales_report') + '?format=csv')
        body = r.content.decode('utf-8-sig')
        self.assertIn('0911111111', body)
        self.assertNotIn('0933333333', body)   # ngoài kỳ
        self.assertNotIn('0944444444', body)   # công ty khác
        self.assertIn("'=HYPERLINK", body)

    def test_anonymous_is_redirected(self):
        from django.test import Client
        r = Client().get(reverse('sales_report'))
        self.assertEqual(r.status_code, 302)

    def test_empty_period_renders(self):
        r = self.client_for(self.sale_b).get(reverse('sales_report') + '?period=custom&date_from=2020-01-01&date_to=2020-01-31')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Không có ai nhắn tin lần đầu')


class SalesDashboardPipelineNoticeTests(SalesTenantFixture):
    def test_zero_revenue_cards_are_replaced_while_every_lead_is_new(self):
        r = self.client_for(self.sale_a).get(reverse('sales_dashboard'))
        self.assertFalse(r.context['pipeline_started'])
        self.assertContains(r, 'Chưa đo được tỷ lệ chốt')
        self.assertNotContains(r, 'doanh thu chốt')

    def test_first_call_hides_the_notice_but_not_yet_the_zero_revenue(self):
        SalesLead.objects.filter(pk=self.lead_a.pk).update(status='contacted')
        r = self.client_for(self.sale_a).get(reverse('sales_dashboard'))
        self.assertNotContains(r, 'Chưa đo được tỷ lệ chốt')
        self.assertNotContains(r, 'doanh thu chốt')

    def test_revenue_appears_once_something_is_won(self):
        SalesLead.objects.filter(pk=self.lead_a.pk).update(status='won', deal_value=600000)
        r = self.client_for(self.sale_a).get(reverse('sales_dashboard'))
        self.assertContains(r, 'doanh thu chốt')


class SalesCallQueueTests(SalesTenantFixture):
    def setUp(self):
        conv = Conversation.objects.create(company=self.company_a, session_id='q1', channel='facebook', user_id='q1')
        Customer.objects.create(
            company=self.company_a, conversation=conv, name='Khách Alpha', phone='0900000001',
            needs_latest='Tôi có thể đăng ký lịch hẹn như thế nào?',
            need_topic='booking', need_topic_source='llm',
        )

    def test_queue_shows_the_need_read_from_the_conversation(self):
        # Lead tự sinh để trống product_interest_text: nhu cầu phải lấy từ hồ sơ chat.
        r = self.client_for(self.sale_a).get(reverse('sales_dashboard'))
        queue = r.context['call_queue']
        self.assertEqual([l.pk for l in queue], [self.lead_a.pk])
        self.assertEqual(queue[0].need_topic['code'], 'booking')
        self.assertContains(r, 'đăng ký lịch hẹn')
        self.assertNotContains(r, 'Khách Beta')

    def test_mark_contacted_button_only_for_writers(self):
        self.assertContains(self.client_for(self.sale_a).get(reverse('sales_dashboard')), 'data-action="mark-contacted" data-lead=')
        self.assertNotContains(self.client_for(self.viewer_a).get(reverse('sales_dashboard')), 'data-action="mark-contacted" data-lead=')

    def test_contacted_lead_leaves_the_new_queue(self):
        SalesLead.objects.filter(pk=self.lead_a.pk).update(status='contacted')
        r = self.client_for(self.sale_a).get(reverse('sales_dashboard'))
        self.assertEqual(r.context['call_queue'], [])


class CustomerListTabsTests(SalesTenantFixture):
    def setUp(self):
        for sid, phone, need, topic in [
            ('t1', '0911000001', 'Giá dịch vụ phục hồi chức năng là bao nhiêu?', 'price'),
            ('t2', '', 'Tôi có thể đăng ký lịch hẹn như thế nào?', 'booking'),
            ('t3', '', 'Giá khám bao nhiêu?', 'price'),
            ('t4', '', 'Câu mới chưa phân loại', ''),
        ]:
            conv = Conversation.objects.create(company=self.company_a, session_id=sid, channel='facebook', user_id=sid)
            Customer.objects.create(
                company=self.company_a, conversation=conv, name=sid, phone=phone,
                needs_latest=need, need_topic=topic, need_topic_source='llm' if topic else '',
            )

    def test_topic_tab_filters_and_counts(self):
        r = self.client_for(self.sale_a).get(reverse('customer_list'), {'topic': 'price'})
        self.assertEqual(r.context['page_obj'].paginator.count, 2)
        tabs = {t['code']: t['count'] for t in r.context['topic_tabs']}
        self.assertEqual(tabs, {'price': 2, 'booking': 1})
        self.assertEqual(r.context['unclassified_count'], 1)
        self.assertContains(r, '1 chưa phân loại')

    def test_unknown_topic_is_ignored(self):
        r = self.client_for(self.sale_a).get(reverse('customer_list'), {'topic': 'nope'})
        self.assertEqual(r.context['page_obj'].paginator.count, 4)

    def test_phone_tabs_and_legacy_param(self):
        c = self.client_for(self.sale_a)
        self.assertEqual(c.get(reverse('customer_list'), {'phone': 'no'}).context['page_obj'].paginator.count, 3)
        self.assertEqual(c.get(reverse('customer_list'), {'has_phone': '1'}).context['page_obj'].paginator.count, 1)

    def test_interest_column_hidden_without_interest_data(self):
        r = self.client_for(self.sale_a).get(reverse('customer_list'))
        self.assertFalse(r.context['show_interest_column'])


class CustomerListCoverageTests(SalesTenantFixture):
    def test_coverage_strip_counts_own_company(self):
        conv = Conversation.objects.create(company=self.company_a, session_id='cov1', channel='facebook', user_id='u')
        Customer.objects.create(company=self.company_a, conversation=conv, name='X', phone='0955555555')
        conv_b = Conversation.objects.create(company=self.company_b, session_id='cov2', channel='facebook', user_id='v')
        Customer.objects.create(company=self.company_b, conversation=conv_b, name='Y', phone='0966666666')
        r = self.client_for(self.sale_a).get(reverse('customer_list'))
        self.assertEqual(r.context['coverage']['total'], 1)
        self.assertEqual(r.context['coverage']['phone'], 1)
        self.assertContains(r, 'Báo cáo khách hàng')


class ViewerLandingTests(SalesTenantFixture):
    """Tài khoản chỉ xem (vd tài khoản đưa cho IRC) vào thẳng Báo cáo khách hàng."""

    def _login(self, username):
        from django.test import Client
        client = Client()
        response = client.post(reverse('login'), {'username': username, 'password': 'pw-member-12345'})
        return response

    def test_viewer_lands_on_the_report(self):
        response = self._login('viewer_a@test')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/sales/report/')

    def test_other_roles_keep_their_landing(self):
        response = self._login('sale_a@test')
        self.assertEqual(response.status_code, 302)
        self.assertNotEqual(response['Location'], '/sales/report/')


class ReportClientFacingTests(SalesTenantFixture):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from datetime import timedelta
        now = timezone.now()
        # Kỳ trước đông hơn kỳ này: báo cáo không được in mức giảm.
        for i in range(5):
            SalesReportViewTests._person(cls.company_a, f'old{i}', 'X', f'09100000{i:02d}', 'Giá?', now - timedelta(days=40))
        SalesReportViewTests._person(cls.company_a, 'new1', 'Y', '0911999999', 'Giá?', now - timedelta(days=2))

    def test_decreases_are_not_shown(self):
        r = self.client_for(self.viewer_a).get(reverse('sales_report'))
        self.assertLess(r.context['kpis']['people_delta'], 0)
        self.assertNotContains(r, '▼')
        self.assertNotContains(r, 'giảm')
        self.assertNotContains(r, 'rp-delta down')

    def test_phone_rate_is_gone(self):
        r = self.client_for(self.viewer_a).get(reverse('sales_report'))
        self.assertNotContains(r, 'Tỉ lệ để lại SĐT')
        self.assertNotContains(r, 'cứ 100 người')
        self.assertNotIn('phone_rate', r.context['kpis'])
        phone_step = [s for s in r.context['funnel'] if s['label'] == 'Để lại số điện thoại'][0]
        self.assertTrue(phone_step['hide_pct'])

    def test_increase_is_still_shown(self):
        from .customer_report import _delta
        self.assertEqual(_delta(12, 10), 20)
        from django.template.loader import render_to_string
        self.assertIn('▲ 20%', render_to_string('core/partials/report_delta.html', {'delta': 20}))
        self.assertNotIn('%', render_to_string('core/partials/report_delta.html', {'delta': -20}))
