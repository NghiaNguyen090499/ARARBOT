"""
Phân loại chủ đề nhu cầu bằng LLM (core/need_topics.py).

Lượt gọi mô hình được giả lập ở ``need_topics._classify_batch_llm`` /
``profile_extraction.call_openai_json`` — test kiểm tra phần hệ thống tự làm:
khử trùng câu, lưu kết quả, bỏ qua phần đã xong, phân loại lại khi câu hoặc bộ
chủ đề đổi, và rơi xuống bảng từ khoá khi mô hình lỗi.
"""
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from . import need_topics
from .admin_models import Company
from .models import Conversation, Customer
from .need_topics import (
    Taxonomy, classify_customers, discover_taxonomy, save_taxonomy, taxonomy_for,
    validate_taxonomy,
)


class TaxonomyTests(SimpleTestCase):
    def test_default_follows_the_industry(self):
        clinic = Company(name='IRC', industry='healthcare')
        shop = Company(name='Shop', industry='mobile_retail')
        self.assertIn('recovery_time', taxonomy_for(clinic).topic_codes)
        self.assertTrue(taxonomy_for(clinic).regions)
        self.assertIn('support', taxonomy_for(shop).topic_codes)
        self.assertEqual(taxonomy_for(shop).regions, [])

    def test_company_taxonomy_overrides_the_default(self):
        company = Company(name='X', industry='healthcare', metadata={'need_taxonomy': {
            'topics': [{'code': 'trial', 'label': 'Học thử', 'description': 'Muốn học thử'},
                       {'code': 'fee', 'label': 'Học phí', 'description': ''}],
        }})
        taxonomy = taxonomy_for(company)
        self.assertEqual(taxonomy.source, 'company')
        # "other" luôn được thêm để câu không rõ ý có chỗ đi.
        self.assertEqual(taxonomy.topic_codes, ['trial', 'fee', 'other'])

    def test_validation_drops_bad_codes_and_rejects_tiny_sets(self):
        taxonomy = validate_taxonomy({'topics': [
            {'code': 'Bad Code', 'label': 'x'}, {'code': 'ok_one', 'label': 'A'},
            {'code': 'ok_one', 'label': 'dup'}, {'code': 'ok_two', 'label': 'B'},
            {'code': 'none', 'label': 'reserved'},
        ]})
        self.assertEqual(taxonomy.topic_codes, ['ok_one', 'ok_two', 'other'])
        self.assertIsNone(validate_taxonomy({'topics': [{'code': 'only', 'label': 'x'}]}))

    def test_version_changes_with_descriptions(self):
        a = Taxonomy(topics=[{'code': 'a', 'label': 'A', 'description': 'x'}])
        b = Taxonomy(topics=[{'code': 'a', 'label': 'A', 'description': 'y'}])
        self.assertNotEqual(a.version, b.version)

    def test_schema_restricts_answers_to_the_taxonomy(self):
        taxonomy = taxonomy_for(Company(name='IRC', industry='healthcare'))
        item = need_topics._schema(taxonomy)['properties']['items']['items']
        self.assertEqual(item['properties']['topics']['items']['enum'], taxonomy.topic_codes)
        self.assertIn('none', item['properties']['region']['enum'])

    def test_prompt_carries_descriptions_not_keywords(self):
        taxonomy = taxonomy_for(Company(name='IRC', industry='healthcare'))
        prompt = need_topics._system_prompt(taxonomy, 'IRC', 'healthcare')
        self.assertIn('Khách mô tả chấn thương', prompt)
        self.assertIn('liệt kê TẤT CẢ chủ đề', prompt)


class PrimaryTopicTests(SimpleTestCase):
    taxonomy = taxonomy_for(Company(name='IRC', industry='healthcare'))

    def test_earliest_topic_in_the_taxonomy_wins_whatever_order_the_model_used(self):
        primary = need_topics._primary_topic
        self.assertEqual(primary(['recovery_time', 'price'], self.taxonomy), 'price')
        self.assertEqual(primary(['remote', 'booking'], self.taxonomy), 'booking')

    def test_other_only_wins_alone_and_unknown_codes_are_dropped(self):
        primary = need_topics._primary_topic
        self.assertEqual(primary(['other', 'location'], self.taxonomy), 'location')
        self.assertEqual(primary(['other'], self.taxonomy), 'other')
        self.assertIsNone(primary(['made_up'], self.taxonomy))
        self.assertIsNone(primary('price', self.taxonomy))


class ClassifyCustomersTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(name='IRC', code='IRC-T', industry='healthcare')

    def _customer(self, sid, need):
        conv = Conversation.objects.create(company=self.company, session_id=sid, channel='facebook', user_id=sid)
        return Customer.objects.create(company=self.company, conversation=conv, needs_latest=need)

    def _fake_llm(self, mapping):
        calls = []

        def fake(texts, taxonomy, company_name, industry):
            calls.append(list(texts))
            return {i: mapping[t] for i, t in enumerate(texts) if t in mapping}
        return fake, calls

    def test_stores_the_model_answer_and_sends_each_distinct_text_once(self):
        a = self._customer('a', 'TTam o dau vay e')
        b = self._customer('b', 'TTam o dau vay e')
        c = self._customer('c', 'Mình mới mổ dây chằng chéo trước')
        fake, calls = self._fake_llm({
            'TTam o dau vay e': ('location', ''),
            'Mình mới mổ dây chằng chéo trước': ('condition', 'knee'),
        })
        with patch.object(need_topics, '_llm_available', return_value=True), \
                patch.object(need_topics, '_classify_batch_llm', side_effect=fake):
            stats = classify_customers(Customer.objects.all())
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(calls[0]), 2)  # câu trùng chỉ gửi một lần
        self.assertEqual(stats['llm'], 3)
        a.refresh_from_db(); c.refresh_from_db()
        self.assertEqual((a.need_topic, a.need_topic_source), ('location', 'llm'))
        self.assertEqual((c.need_topic, c.body_region), ('condition', 'knee'))
        self.assertTrue(a.need_topic_hash)

    def test_second_run_costs_nothing_until_the_need_changes(self):
        c = self._customer('a', 'Giá khám bao nhiêu?')
        fake, calls = self._fake_llm({'Giá khám bao nhiêu?': ('price', ''), 'Cho em đặt lịch sáng mai': ('booking', '')})
        with patch.object(need_topics, '_llm_available', return_value=True), \
                patch.object(need_topics, '_classify_batch_llm', side_effect=fake):
            classify_customers(Customer.objects.all())
            classify_customers(Customer.objects.all())
            self.assertEqual(len(calls), 1)
            Customer.objects.filter(pk=c.pk).update(needs_latest='Cho em đặt lịch sáng mai')
            classify_customers(Customer.objects.all())
        self.assertEqual(len(calls), 2)
        c.refresh_from_db()
        self.assertEqual(c.need_topic, 'booking')

    def test_changing_the_taxonomy_reclassifies(self):
        self._customer('a', 'Giá khám bao nhiêu?')
        fake, calls = self._fake_llm({'Giá khám bao nhiêu?': ('price', '')})
        with patch.object(need_topics, '_llm_available', return_value=True), \
                patch.object(need_topics, '_classify_batch_llm', side_effect=fake):
            classify_customers(Customer.objects.all())
            taxonomy = taxonomy_for(self.company)
            taxonomy.topics[2]['description'] += ' Kể cả hỏi giá gói.'
            save_taxonomy(self.company, taxonomy)
            classify_customers(Customer.objects.all())
        self.assertEqual(len(calls), 2)

    def test_model_failure_falls_back_to_rules_and_is_retried(self):
        c = self._customer('a', 'Giá dịch vụ phục hồi chức năng là bao nhiêu?')
        with patch.object(need_topics, '_llm_available', return_value=True), \
                patch.object(need_topics, '_classify_batch_llm', return_value={}):
            stats = classify_customers(Customer.objects.all())
        self.assertEqual(stats['rules'], 1)
        c.refresh_from_db()
        self.assertEqual((c.need_topic, c.need_topic_source, c.need_topic_hash), ('price', 'rules', ''))

        fake, calls = self._fake_llm({c.needs_latest: ('price', '')})
        with patch.object(need_topics, '_llm_available', return_value=True), \
                patch.object(need_topics, '_classify_batch_llm', side_effect=fake):
            classify_customers(Customer.objects.all())
        self.assertEqual(len(calls), 1)  # kết quả dự phòng không được coi là xong
        c.refresh_from_db()
        self.assertEqual(c.need_topic_source, 'llm')

    def test_answers_outside_the_taxonomy_are_rejected(self):
        self._customer('a', 'cho mình hỏi')
        with patch.object(need_topics, '_llm_available', return_value=True), \
                patch('core.profile_extraction.call_openai_json', return_value={'items': [
                    {'i': 1, 'topics': ['invented_topic'], 'region': 'none'},
                ]}):
            stats = classify_customers(Customer.objects.all())
        self.assertEqual(stats['llm'], 0)

    def test_batch_parsing_maps_numbers_back_to_texts(self):
        taxonomy = taxonomy_for(self.company)
        with patch('core.profile_extraction.call_openai_json', return_value={'items': [
            {'i': 2, 'topics': ['remote', 'booking'], 'region': 'none'},
            {'i': 1, 'topics': ['condition'], 'region': 'knee'},
            {'i': 9, 'topics': ['price'], 'region': 'none'},
        ]}) as call:
            out = need_topics._classify_batch_llm(['đau gối', 'đặt lịch'], taxonomy, 'IRC', 'healthcare')
        self.assertEqual(out, {0: ('condition', 'knee'), 1: ('booking', '')})
        self.assertIn('1. đau gối\n2. đặt lịch', call.call_args.args[1])

    def test_cleared_need_clears_the_topic(self):
        c = self._customer('a', '')
        Customer.objects.filter(pk=c.pk).update(need_topic='price', need_topic_source='llm')
        classify_customers(Customer.objects.all())
        c.refresh_from_db()
        self.assertEqual(c.need_topic, '')

    def test_discovery_returns_a_validated_taxonomy(self):
        reply = {'topics': [
            {'code': 'booking', 'label': 'Đặt lịch', 'description': 'd'},
            {'code': 'price', 'label': 'Giá', 'description': 'd'},
            {'code': 'insurance', 'label': 'Bảo hiểm', 'description': 'd'},
        ], 'regions': [{'code': 'knee', 'label': 'Gối', 'description': 'd'}]}
        with patch('core.profile_extraction.call_openai_json', return_value=reply):
            taxonomy = discover_taxonomy(self.company, [('Giá?', 10)] * 3)
        self.assertEqual(taxonomy.topic_codes, ['booking', 'price', 'insurance', 'other'])
        self.assertEqual(taxonomy.region_codes, ['knee'])

    def test_command_dry_run_counts_without_calling(self):
        self._customer('a', 'Giá?')
        self._customer('b', 'Giá?')
        out = StringIO()
        with patch.object(need_topics, '_classify_batch_llm') as llm:
            call_command('classify_need_topics', '--company', 'IRC-T', '--dry-run', stdout=out)
        llm.assert_not_called()
        self.assertIn('2 cần phân loại (1 câu khác nhau', out.getvalue())

    def test_extraction_task_classifies_the_customer(self):
        from . import tasks
        conv = Conversation.objects.create(company=self.company, session_id='task1', channel='facebook', user_id='u')
        customer = Customer.objects.create(company=self.company, conversation=conv, needs_latest='Giá?')
        with patch('core.profile_extraction.extract_profile', return_value={'backend': 'openai'}), \
                patch('core.customer_ingest.apply_profile', return_value=(customer, None, None)), \
                patch.object(need_topics, 'classify_customer_safely') as classify:
            tasks.extract_customer_profile_task.run('task1')
        classify.assert_called_once_with(customer)
