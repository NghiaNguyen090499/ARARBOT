"""
Nhắc lại khách im lặng (core/followup.py).

Điều phải khoá chặt: không bao giờ gửi ngoài 24h, không gửi khi không chắc, chế độ xem
trước không tự gửi gì, khách/nhân viên nhắn là huỷ, và tin nhắc không làm đẹp KPI nhân viên.
"""
import json
from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.utils import timezone

from core import followup
from core.admin_models import Company, UserRole
from core.facebook_models import FacebookPage
from core.irc_outbound_sync import classify_outbound
from core.models import Conversation, FollowUp, Message

VN = ZoneInfo('Asia/Ho_Chi_Minh')


def vn(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=VN)


class ComputeDueAtTests(TestCase):
    cfg = followup.normalize_settings(None)

    def _due(self, last_in):
        slot = followup.compute_due_at(last_in, self.cfg)
        return slot[0].astimezone(VN) if slot else None

    def test_in_window_sends_23h_later(self):
        self.assertEqual(self._due(vn(2026, 11, 23, 15)), vn(2026, 11, 24, 14))
        self.assertEqual(self._due(vn(2026, 11, 23, 21, 30)), vn(2026, 11, 24, 20, 30))

    def test_late_night_moves_earlier_not_later(self):
        # 23:30 → target 22:30 hôm sau (ngoài khung) → 21:45 cùng hôm đó
        self.assertEqual(self._due(vn(2026, 11, 23, 23, 30)), vn(2026, 11, 24, 21, 45))

    def test_early_morning_moves_to_previous_evening(self):
        # 07:00 → target 06:00 hôm sau → 21:45 tối của chính ngày khách nhắn
        self.assertEqual(self._due(vn(2026, 11, 23, 7)), vn(2026, 11, 23, 21, 45))
        self.assertEqual(self._due(vn(2026, 11, 23, 9, 20)), vn(2026, 11, 23, 21, 45))

    def test_never_past_hard_deadline_for_any_minute_of_day(self):
        start = vn(2026, 11, 23, 0)
        for minute in range(0, 24 * 60, 7):
            last_in = start + timedelta(minutes=minute)
            due, hard = followup.compute_due_at(last_in, self.cfg)
            self.assertLessEqual(due, hard)
            self.assertLess(due - last_in, timedelta(hours=24))
            self.assertGreaterEqual(due - last_in, timedelta(hours=12))
            local = due.astimezone(VN).time()
            self.assertTrue(datetime.strptime('08:30', '%H:%M').time() <= local
                            <= datetime.strptime('22:00', '%H:%M').time())

    def test_preview_opens_review_4h_earlier_but_not_before_min_gap(self):
        last_in = vn(2026, 11, 27, 10, 53)
        due, hard = followup.compute_due_at(last_in, self.cfg)
        opened = followup.review_open_at(due, last_in, self.cfg)
        self.assertEqual(opened.astimezone(VN), vn(2026, 11, 28, 5, 53))
        self.assertEqual(hard - opened, timedelta(hours=4, minutes=30))
        last_in = vn(2026, 11, 27, 9, 20)            # gửi 21:45 cùng ngày → mở ≥ 12h sau
        due, _ = followup.compute_due_at(last_in, self.cfg)
        self.assertEqual(followup.review_open_at(due, last_in, self.cfg), last_in + timedelta(hours=12))

    def test_settings_cap_delay_below_24h(self):
        cfg = followup.normalize_settings({'delay_minutes': 30 * 60, 'safety_minutes': 0})
        self.assertEqual(cfg['delay_minutes'], followup.MAX_DELAY_MINUTES)
        self.assertGreaterEqual(cfg['safety_minutes'], 15)


class RenderTests(TestCase):
    cfg = followup.normalize_settings(None)

    def test_uses_full_template_when_vars_present(self):
        text = followup.render_text('G2_ASKED', {'xung_ho': 'anh/chị', 'chu_de': 'đau gối'}, self.cfg)
        self.assertIn('đau gối', text)
        self.assertTrue(text.startswith('Dạ'))

    def test_falls_back_to_plain_template(self):
        text = followup.render_text('G2_ASKED', {'xung_ho': 'anh/chị', 'chu_de': None}, self.cfg)
        self.assertIn('thông tin bên em gửi', text)
        self.assertNotIn('{', text)

    def test_rejects_unknown_variables(self):
        cfg = followup.normalize_settings({'templates': {'G4_HESITATE': ['Giá {gia} nhé']}})
        self.assertIsNone(followup.render_text('G4_HESITATE', {'xung_ho': 'anh'}, cfg))

    def test_ad_click_payload(self):
        msg = Message(raw={'message': {'quick_reply': {'payload': json.dumps({'is_csm': True, 'ad_id': '5257'})}}})
        self.assertEqual(followup.ad_click_payload(msg)['ad_id'], '5257')
        self.assertEqual(followup.ad_click_payload(Message(raw={'message': {'text': 'hi'}})), {})

    def test_bot_url_from_prediction_base(self):
        self.assertEqual(
            followup.bot_followup_url('https://irc.example/api/v1/prediction/flow-1'),
            'https://irc.example/api/v1/followup/evaluate',
        )


class FollowUpFlowTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='IRC', code='IRC-FU', slug='irc-fu')
        self.user = User.objects.create_user('agent@fu.test', 'agent@fu.test', 'pw-test-12345')
        UserRole.objects.create(user=self.user, company=self.company, role='manager')
        self.page = FacebookPage.objects.create(
            user=self.user, company=self.company, page_id='fu-page', page_name='FU Page',
            app_id='a', app_secret='s', page_access_token='tok', status='active', is_active=True,
            metadata={'followup': {'enabled': True, 'mode': 'preview'}},
        )
        self.conv = Conversation.objects.create(
            company=self.company, session_id='facebook:fu-1', channel='facebook', user_id='fu-1',
            mode='bot', metadata={'page_id': 'fu-page'},
        )

    def _silence(self, hours_ago=23.2, ad=False):
        ts = timezone.now() - timedelta(hours=hours_ago)
        raw = {'message': {'mid': 'm-in-1', 'text': 'Chi phí điều trị như thế nào?'}}
        if ad:
            raw['message']['quick_reply'] = {'payload': json.dumps({'is_csm': True, 'ad_id': '99'})}
        inbound = Message.objects.create(session_id=self.conv.session_id, direction='in',
                                         text='Chi phí điều trị như thế nào?', raw=raw, ts=ts)
        Message.objects.create(session_id=self.conv.session_id, direction='out', text='Dạ chi phí...',
                               raw={'source': 'flowise-bot'}, ts=ts + timedelta(seconds=20))
        return inbound

    def _follow_up(self, inbound, due_offset=-1):
        now = timezone.now()
        return FollowUp.objects.create(
            company=self.company, conversation=self.conv, session_id=self.conv.session_id,
            page_id='fu-page', last_customer_message=inbound, last_customer_message_at=inbound.ts,
            due_at=now + timedelta(minutes=due_offset),
            hard_deadline=inbound.ts + timedelta(hours=24) - timedelta(minutes=30),
            mode=FollowUp.MODE_PREVIEW,
        )

    BOT_SEND = {
        'decision': 'send', 'group': 'G2_ASKED', 'groupTags': ['G2_ASKED'], 'reasonCode': 'g2_asked',
        'reasonText': 'Hỏi giá/dịch vụ rồi im', 'vars': {'xung_ho': 'anh/chị', 'chu_de': 'đau gối'},
    }

    def test_preview_schedule_uses_review_lead(self):
        inbound = self._silence(hours_ago=2)
        followup.schedule_candidates()
        fu = FollowUp.objects.get()
        live_due, _ = followup.compute_due_at(inbound.ts, followup.normalize_settings(None))
        self.assertEqual(fu.due_at, max(live_due - timedelta(hours=4), inbound.ts + timedelta(hours=12)))

    @patch('core.followup.in_send_window', return_value=False)
    @patch('core.followup_views.in_send_window', return_value=False)
    @patch('core.followup.evaluate_with_bot')
    def test_manual_send_blocked_outside_window(self, evaluate, *_):
        evaluate.return_value = self.BOT_SEND
        fu = self._follow_up(self._silence())
        followup.process_due()
        resp = self._client().post(f'/api_dashboard/followups/{fu.pk}/send/', data='{}',
                                   content_type='application/json')
        self.assertEqual(resp.status_code, 409)
        self.assertIn('Ngoài khung giờ', resp.json()['error'])

    def test_schedule_creates_one_record_per_silence(self):
        with patch('core.followup.compute_due_at', wraps=followup.compute_due_at):
            self._silence(hours_ago=2)
            self.assertEqual(followup.schedule_candidates(), 1)
            self.assertEqual(followup.schedule_candidates(), 0)
        fu = FollowUp.objects.get()
        self.assertEqual(fu.status, FollowUp.STATUS_SCHEDULED)
        self.assertLessEqual(fu.due_at, fu.hard_deadline)

    def test_disabled_page_schedules_nothing(self):
        self.page.metadata = {'followup': {'enabled': False}}
        self.page.save()
        self._silence(hours_ago=2)
        self.assertEqual(followup.schedule_candidates(), 0)

    @patch('core.followup.evaluate_with_bot')
    def test_preview_mode_never_sends(self, evaluate):
        evaluate.return_value = self.BOT_SEND
        fu = self._follow_up(self._silence())
        with patch('core.messaging.send_message_by_channel') as send:
            followup.process_due()
            send.assert_not_called()
        fu.refresh_from_db()
        self.assertEqual(fu.status, FollowUp.STATUS_PENDING_REVIEW)
        self.assertIn('đau gối', fu.message_text)

    @patch('core.followup.evaluate_with_bot')
    def test_live_mode_sends_with_update_type_and_keeps_kpi_clean(self, evaluate):
        evaluate.return_value = self.BOT_SEND
        self.page.metadata = {'followup': {'enabled': True, 'mode': 'live'}}
        self.page.save()
        fu = self._follow_up(self._silence())
        fu.mode = FollowUp.MODE_LIVE
        fu.save()
        with patch('core.messaging.send_message_by_channel', return_value=(True, {'message_id': 'mid-out'})) as send:
            followup.process_due()
        fu.refresh_from_db()
        self.assertEqual(fu.status, FollowUp.STATUS_SENT)
        self.assertEqual(send.call_args.kwargs.get('messaging_type'), 'UPDATE')
        self.conv.refresh_from_db()
        self.assertIsNone(self.conv.last_agent_reply_at)
        sent = fu.sent_message
        self.assertEqual(sent.raw['source'], 'followup')
        self.assertEqual(classify_outbound(sent), ('followup', None))

    @patch('core.followup.evaluate_with_bot')
    def test_bot_skip_is_recorded(self, evaluate):
        evaluate.return_value = {'decision': 'skip', 'reasonCode': 'has_phone', 'reasonText': 'Khách đã để lại số'}
        fu = self._follow_up(self._silence())
        followup.process_due()
        fu.refresh_from_db()
        self.assertEqual(fu.status, FollowUp.STATUS_SKIPPED)
        self.assertEqual(fu.reason_code, 'has_phone')

    @patch('core.followup.evaluate_with_bot', side_effect=followup.BotUnavailable('timeout'))
    def test_bot_down_retries_then_fails_never_sends(self, _evaluate):
        fu = self._follow_up(self._silence())
        for _ in range(followup.MAX_ATTEMPTS):
            followup.process_due()
        fu.refresh_from_db()
        self.assertEqual(fu.status, FollowUp.STATUS_FAILED)
        self.assertFalse(Message.objects.filter(raw__source='followup').exists())

    @patch('core.followup.evaluate_with_bot')
    def test_past_deadline_expires_without_calling_bot(self, evaluate):
        inbound = self._silence(hours_ago=23.8)
        fu = self._follow_up(inbound)
        followup.process_due()
        fu.refresh_from_db()
        self.assertEqual(fu.status, FollowUp.STATUS_EXPIRED)
        evaluate.assert_not_called()

    @patch('core.followup.evaluate_with_bot')
    def test_staff_message_blocks(self, evaluate):
        inbound = self._silence()
        Message.objects.create(session_id=self.conv.session_id, direction='out', text='Em gọi anh nhé',
                               raw={'source': 'facebook-echo'}, ts=timezone.now() - timedelta(hours=1))
        fu = self._follow_up(inbound)
        followup.process_due()
        fu.refresh_from_db()
        self.assertEqual(fu.reason_code, 'staff_involved')
        evaluate.assert_not_called()

    @patch('core.followup.evaluate_with_bot')
    def test_old_staff_reply_still_goes_to_bot(self, evaluate):
        # Nhân viên là người trả lời chính: xin số 20 giờ trước rồi khách im -> vẫn xét nhắc.
        evaluate.return_value = self.BOT_SEND
        inbound = self._silence()
        Message.objects.create(session_id=self.conv.session_id, direction='out', text='Anh cho em xin số ạ',
                               raw={'source': 'facebook-echo'}, ts=timezone.now() - timedelta(hours=20))
        fu = self._follow_up(inbound)
        followup.process_due()
        fu.refresh_from_db()
        self.assertEqual(fu.status, FollowUp.STATUS_PENDING_REVIEW)
        self.assertEqual(evaluate.call_args.kwargs['staff_quiet_hours'], 3)

    @patch('core.followup.evaluate_with_bot')
    def test_human_mode_blocks_only_when_configured(self, evaluate):
        evaluate.return_value = self.BOT_SEND
        self.conv.mode = 'human'
        self.conv.save()
        first = self._follow_up(self._silence())
        followup.process_due()
        first.refresh_from_db()
        self.assertEqual(first.status, FollowUp.STATUS_PENDING_REVIEW)

        evaluate.reset_mock()
        self.page.metadata = {'followup': {'enabled': True, 'mode': 'preview', 'skip_human_mode': True}}
        self.page.save()
        fu = self._follow_up(Message.objects.create(
            session_id=self.conv.session_id, direction='in', text='alo', ts=timezone.now() - timedelta(hours=23),
        ))
        Message.objects.create(session_id=self.conv.session_id, direction='out', text='Dạ',
                               raw={'source': 'flowise-bot'}, ts=timezone.now() - timedelta(hours=22, minutes=59))
        followup.process_due()
        fu.refresh_from_db()
        self.assertEqual(fu.reason_code, 'human_mode')
        evaluate.assert_not_called()

    def test_customer_message_cancels_and_marks_reply(self):
        fu = self._follow_up(self._silence(), due_offset=60)
        followup.on_customer_message(self.conv.session_id)
        fu.refresh_from_db()
        self.assertEqual(fu.status, FollowUp.STATUS_CANCELLED)

        sent = self._follow_up(Message.objects.create(session_id=self.conv.session_id, direction='in',
                                                      text='ok', ts=timezone.now() - timedelta(hours=5)))
        sent.status = FollowUp.STATUS_SENT
        sent.sent_at = timezone.now() - timedelta(minutes=5)
        sent.save()
        followup.on_customer_message(self.conv.session_id)
        sent.refresh_from_db()
        self.assertIsNotNone(sent.customer_replied_at)

    @patch('core.followup.evaluate_with_bot')
    def test_ad_signal_forwarded_to_bot(self, evaluate):
        evaluate.return_value = {'decision': 'skip', 'reasonCode': 'no_interest'}
        fu = self._follow_up(self._silence(ad=True))
        followup.process_due()
        ad_signal = evaluate.call_args.args[2]
        self.assertTrue(ad_signal['lastIsAdClick'])
        self.assertEqual(ad_signal['adId'], '99')

    # ------------------------------------------------------------- views

    def _client(self):
        client = Client()
        client.force_login(self.user)
        return client

    @patch('core.followup_views.in_send_window', return_value=True)
    @patch('core.followup.evaluate_with_bot')
    def test_review_send_and_skip_endpoints(self, evaluate, _window):
        evaluate.return_value = self.BOT_SEND
        fu = self._follow_up(self._silence())
        followup.process_due()
        client = self._client()

        page = client.get('/nhac-lai/')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Nhắc lại khách')

        listing = client.get('/api_dashboard/followups/?status=pending_review').json()
        self.assertEqual([i['id'] for i in listing['items']], [str(fu.pk)])

        with patch('core.messaging.send_message_by_channel', return_value=(True, {'message_id': 'x'})):
            resp = client.post(f'/api_dashboard/followups/{fu.pk}/send/',
                               data=json.dumps({'text': 'Dạ anh/chị ơi, em nhắn lại ạ.'}),
                               content_type='application/json')
        self.assertEqual(resp.status_code, 200, resp.content)
        fu.refresh_from_db()
        self.assertEqual(fu.status, FollowUp.STATUS_SENT)
        self.assertTrue(fu.was_edited)
        self.assertEqual(fu.decided_by, self.user)

        again = client.post(f'/api_dashboard/followups/{fu.pk}/skip/', data='{}', content_type='application/json')
        self.assertEqual(again.status_code, 409)

    def test_settings_endpoint_validates_templates(self):
        client = self._client()
        bad = client.post('/api_dashboard/followups/settings/fu-page/',
                          data=json.dumps({'templates': {'G1_AD_CLICK': ['Giá {gia}']}}),
                          content_type='application/json')
        self.assertEqual(bad.status_code, 400)
        ok = client.post('/api_dashboard/followups/settings/fu-page/',
                         data=json.dumps({'enabled': True, 'mode': 'live', 'delay_minutes': 2000}),
                         content_type='application/json')
        self.assertEqual(ok.status_code, 200)
        self.page.refresh_from_db()
        self.assertEqual(self.page.metadata['followup']['mode'], 'live')
        self.assertEqual(self.page.metadata['followup']['delay_minutes'], followup.MAX_DELAY_MINUTES)

    @patch('core.followup.notify_bot_opt_out')
    def test_conversation_opt_out_cancels_open(self, notify):
        fu = self._follow_up(self._silence(), due_offset=60)
        resp = self._client().post(
            f'/api_dashboard/conversations/{self.conv.session_id}/followup/',
            data=json.dumps({'action': 'opt_out', 'value': True}), content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['opt_out'])
        fu.refresh_from_db()
        self.assertEqual(fu.status, FollowUp.STATUS_CANCELLED)
        notify.assert_called_once()

    # ------------------------------------------------------------- khách nhắn cuối

    @patch('core.followup.evaluate_with_bot')
    def test_closing_ack_after_reply_still_goes_to_bot(self, evaluate):
        evaluate.return_value = self.BOT_SEND
        inbound = self._silence(hours_ago=23.3)
        ack = Message.objects.create(session_id=self.conv.session_id, direction='in', text='Dạ vâng em cảm ơn ạ',
                                     ts=timezone.now() - timedelta(hours=23.2))
        fu = self._follow_up(ack)
        followup.process_due()
        fu.refresh_from_db()
        self.assertEqual(fu.status, FollowUp.STATUS_PENDING_REVIEW)
        evaluate.assert_called_once()

    @patch('core.followup.evaluate_with_bot')
    def test_real_unanswered_question_not_nudged(self, evaluate):
        self._silence(hours_ago=23.3)
        question = Message.objects.create(session_id=self.conv.session_id, direction='in', text='Hà Nội',
                                          ts=timezone.now() - timedelta(hours=23.2))
        fu = self._follow_up(question)
        followup.process_due()
        fu.refresh_from_db()
        self.assertEqual(fu.reason_code, 'last_is_customer')
        evaluate.assert_not_called()

    def test_unanswered_tab_lists_real_questions_only(self):
        self._silence(hours_ago=5)
        Message.objects.create(session_id=self.conv.session_id, direction='in', text='Cơ sở ở đâu ạ',
                               ts=timezone.now() - timedelta(hours=4))
        other = Conversation.objects.create(company=self.company, session_id='facebook:fu-2', channel='facebook',
                                            user_id='fu-2', metadata={'page_id': 'fu-page'})
        Message.objects.create(session_id=other.session_id, direction='in', text='giá?', ts=timezone.now() - timedelta(hours=3))
        Message.objects.create(session_id=other.session_id, direction='out', text='Dạ...', raw={'source': 'agent'},
                               ts=timezone.now() - timedelta(hours=2, minutes=50))
        Message.objects.create(session_id=other.session_id, direction='in', text='Ok cảm ơn ạ',
                               ts=timezone.now() - timedelta(hours=2))
        data = self._client().get('/api_dashboard/followups/?status=unanswered').json()
        self.assertEqual([i['session_id'] for i in data['items']], [self.conv.session_id])
        item = data['items'][0]
        self.assertIn('Cơ sở ở đâu', item['last_customer_text'])
        self.assertGreater(item['seconds_to_deadline'], 19 * 3600)
        self.assertEqual(data['stats']['unanswered'], 1)
        page = self._client().get('/nhac-lai/')
        self.assertContains(page, 'Chờ trả lời')

    def test_thread_endpoint_labels_senders(self):
        self._silence(hours_ago=5)
        Message.objects.create(session_id=self.conv.session_id, direction='out', text='Anh cho em xin số ạ',
                               raw={'source': 'facebook-echo'}, ts=timezone.now() - timedelta(hours=4))
        Message.objects.create(session_id=self.conv.session_id, direction='out', text='Dạ anh ơi, em nhắn lại...',
                               raw={'source': 'followup'}, ts=timezone.now() - timedelta(hours=3))
        Message.objects.create(session_id=self.conv.session_id, direction='in', text='Ok cảm ơn',
                               ts=timezone.now() - timedelta(hours=2))
        data = self._client().get(f'/api_dashboard/followups/thread/?session={self.conv.session_id}').json()
        kinds = [m['kind'] for m in data['messages']]
        self.assertEqual(kinds, ['customer', 'bot', 'staff', 'followup', 'customer'])
        self.assertTrue(data['messages'][-1]['is_ack'])
        other = Company.objects.create(name='Other', code='OTHER-FU', slug='other-fu')
        Conversation.objects.create(company=other, session_id='facebook:other-1', channel='facebook', user_id='o1')
        self.assertEqual(self._client().get('/api_dashboard/followups/thread/?session=facebook:other-1').status_code, 404)

    def test_closing_ack_detector(self):
        for text in ['Ok', 'Dạ vâng em cảm ơn ạ', 'Cam on bac sy nhe', 'Ukie nhé', 'Xin cám ơn']:
            self.assertTrue(followup.is_closing_ack(text), text)
        for text in ['Ha Nội', '[Image]', 'dạ', 'Ok vậy chi phí sao ạ', 'Tôi đi khám lại bác sĩ']:
            self.assertFalse(followup.is_closing_ack(text), text)

    def test_conversation_detail_and_inbox_render(self):
        client = self._client()
        self._follow_up(self._silence(), due_offset=60)
        detail = client.get(f'/c/{self.conv.session_id}')
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, 'followupCard')
