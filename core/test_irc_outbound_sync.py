from unittest.mock import Mock, patch

from django.test import SimpleTestCase, TestCase, override_settings

from core.irc_outbound_sync import (
    IrcOutboundRetryable,
    build_facebook_outbound_ingest_url,
    classify_outbound,
    sync_outbound_message,
)
from core.models import Message


def _message(source=None, direction='out', text='Dạ anh cho em xin SĐT ạ', **raw):
    payload = dict(raw)
    if source is not None:
        payload['source'] = source
    return Mock(
        id='11111111-1111-1111-1111-111111111111',
        session_id='facebook:psid-1',
        direction=direction,
        text=text,
        raw=payload,
        ts=None,
    )


class ClassifyOutboundTests(SimpleTestCase):
    def test_nhan_vien_go_tren_facebook_hay_trong_chatdash_la_staff(self):
        self.assertEqual(classify_outbound(_message('facebook-echo')), ('staff', None))
        self.assertEqual(classify_outbound(_message('agent')), ('staff', None))

    def test_bot_tu_gui_kem_mid_tin_khach(self):
        self.assertEqual(
            classify_outbound(_message('flowise-bot', original_mid='mid.khach.1')),
            ('bot', 'mid.khach.1'),
        )

    @patch('core.irc_outbound_sync._draft_original_mid', return_value='mid.khach.2')
    def test_nhap_duyet_nguyen_van_la_bot_nhap_da_sua_la_staff(self, _draft_mid):
        self.assertEqual(
            classify_outbound(_message('draft-approved', draft_id='d1', draft_was_edited=False)),
            ('bot', 'mid.khach.2'),
        )
        self.assertEqual(
            classify_outbound(_message('draft-approved', draft_id='d1', draft_was_edited=True)),
            ('staff', None),
        )

    def test_khong_bao_tin_khach_tin_dong_bo_graph_tin_rong_va_kenh_khac(self):
        self.assertIsNone(classify_outbound(_message('facebook-echo', direction='in')))
        self.assertIsNone(classify_outbound(_message('facebook-graph')))
        self.assertIsNone(classify_outbound(_message('facebook-echo', text='  ')))
        self.assertIsNone(classify_outbound(_message('facebook-echo', hidden_duplicate=True)))
        zalo = _message('agent')
        zalo.session_id = 'zalo:abc'
        self.assertIsNone(classify_outbound(zalo))

    def test_url_la_anh_em_cua_ingest(self):
        self.assertEqual(
            build_facebook_outbound_ingest_url('https://irc-asa.arar.vn/api/v1/prediction'),
            'https://irc-asa.arar.vn/api/v1/ingest/facebook/outbound',
        )


@override_settings(
    FLOWISE_API_BASE='https://irc-asa.arar.vn/api/v1/prediction',
    FLOWISE_API_TOKEN='sync-token',
    FLOWISE_ALLOWED_HOSTS=['irc-asa.arar.vn'],
    FLOWISE_ALLOW_PRIVATE_HOSTS=False,
    DEBUG=False,
)
class SyncOutboundMessageTests(TestCase):
    def setUp(self):
        page = Mock(company=None)
        page.get_flowise_config.return_value = {}
        patchers = [
            patch('core.irc_outbound_sync._page_for', return_value=page),
            patch('core.network_security.validate_outbound_url', return_value=(True, '')),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def _create(self, **raw):
        return Message.objects.create(
            session_id='facebook:psid-sync',
            direction='out',
            type='text',
            text='Dạ anh cho em xin SĐT ạ',
            raw=raw,
        )

    @patch('core.irc_outbound_sync.requests.post')
    def test_gui_tin_nhan_vien_voi_mid_facebook(self, post):
        response = Mock(status_code=200, content=b'{}')
        response.json.return_value = {'status': 'stored'}
        post.return_value = response
        message = self._create(source='facebook-echo', message={'mid': 'm_staff_1'})

        status = sync_outbound_message(str(message.id))

        self.assertEqual(status, 'stored')
        body = post.call_args.kwargs['json']
        self.assertEqual(post.call_args.kwargs['url'], 'https://irc-asa.arar.vn/api/v1/ingest/facebook/outbound')
        self.assertEqual(body['messageId'], 'm_staff_1')
        self.assertEqual(body['senderKind'], 'staff')
        self.assertEqual(body['source'], 'facebook-echo')
        self.assertEqual(post.call_args.kwargs['headers']['Authorization'], 'Bearer sync-token')

    @patch('core.irc_outbound_sync.requests.post')
    def test_khong_co_mid_thi_dung_id_chatdash(self, post):
        post.return_value = Mock(status_code=200, content=b'')
        message = self._create(source='agent')

        sync_outbound_message(str(message.id))

        self.assertEqual(post.call_args.kwargs['json']['messageId'], f'chatdash-out:{message.id}')

    @patch('core.irc_outbound_sync.requests.post')
    def test_irc_loi_5xx_thi_thu_lai_4xx_thi_bo(self, post):
        message = self._create(source='agent')
        post.return_value = Mock(status_code=503, content=b'')
        with self.assertRaises(IrcOutboundRetryable):
            sync_outbound_message(str(message.id))
        post.return_value = Mock(status_code=422, content=b'')
        self.assertEqual(sync_outbound_message(str(message.id)), 'rejected_422')

    @patch('core.irc_outbound_sync.requests.post')
    def test_tin_khong_can_bao_thi_khong_goi_irc(self, post):
        message = self._create(source='facebook-graph')

        self.assertEqual(sync_outbound_message(str(message.id)), 'skipped')
        post.assert_not_called()


class OutboundSignalTests(TestCase):
    @patch('core.tasks.sync_outbound_message_to_irc_task.delay')
    def test_tin_gui_di_hen_task_sau_commit_tin_khach_thi_khong(self, delay):
        with self.captureOnCommitCallbacks(execute=True):
            out = Message.objects.create(
                session_id='facebook:psid-signal', direction='out', type='text',
                text='Dạ em chào anh', raw={'source': 'facebook-echo'},
            )
            Message.objects.create(
                session_id='facebook:psid-signal', direction='in', type='text',
                text='Chào em', raw={},
            )

        delay.assert_called_once_with(str(out.id))
