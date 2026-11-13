"""
Lịch chạy bot theo giờ.

Điểm phải giữ bằng mọi giá: ngoài giờ bot không biến mất, nó hạ xuống chế độ
duyệt tin; và tới giờ mở cửa hội thoại phải tự quay lại chạy tự động, trừ khi
đã có người thật nhận.
"""
from datetime import datetime
from unittest.mock import Mock
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase, override_settings

from core.bot_schedule import (
    is_within_schedule,
    next_transition,
    normalize_schedule,
    resolve_bot_schedule,
    schedule_forces_review,
    schedule_status,
)
from core.draft_utils import review_mode_configured, review_mode_enabled

SAIGON = ZoneInfo('Asia/Ho_Chi_Minh')


def office_hours(**overrides):
    schedule = {
        'enabled': True,
        'timezone': 'Asia/Ho_Chi_Minh',
        'windows': {
            'mon': [['08:00', '17:30']],
            'tue': [['08:00', '17:30']],
            'wed': [['08:00', '17:30']],
            'thu': [['08:00', '17:30']],
            'fri': [['08:00', '17:30']],
            'sat': [['08:00', '12:00']],
            'sun': [],
        },
    }
    schedule.update(overrides)
    return normalize_schedule(schedule)


def at(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=SAIGON)


class NormalizeScheduleTests(SimpleTestCase):
    def test_missing_schedule_is_unconfigured(self):
        self.assertIsNone(normalize_schedule(None))
        self.assertIsNone(normalize_schedule({}))
        self.assertIsNone(normalize_schedule({'enabled': False}))

    def test_windows_accept_dict_and_pair_forms(self):
        schedule = normalize_schedule({
            'enabled': True,
            'windows': {
                'mon': [{'start': '8:00', 'end': '17:30'}],
                'tue': [['09:00', '18:00']],
            },
        })
        self.assertEqual(schedule['windows']['mon'], [['08:00', '17:30']])
        self.assertEqual(schedule['windows']['tue'], [['09:00', '18:00']])
        self.assertEqual(schedule['windows']['sun'], [])

    def test_invalid_entries_are_dropped_not_fatal(self):
        schedule = normalize_schedule({
            'enabled': True,
            'windows': {'mon': [['xx:yy', '17:30'], ['08:00', '12:00'], 'rác']},
        })
        self.assertEqual(schedule['windows']['mon'], [['08:00', '12:00']])

    def test_windows_are_sorted_by_start(self):
        schedule = normalize_schedule({
            'enabled': True,
            'windows': {'mon': [['13:30', '17:30'], ['08:00', '12:00']]},
        })
        self.assertEqual(schedule['windows']['mon'], [['08:00', '12:00'], ['13:30', '17:30']])

    @override_settings(TIME_ZONE='Asia/Ho_Chi_Minh')
    def test_broken_timezone_falls_back_instead_of_crashing(self):
        schedule = normalize_schedule({
            'enabled': True,
            'timezone': 'Mars/Olympus_Mons',
            'windows': {'mon': [['08:00', '17:30']]},
        })
        # Múi giờ hỏng không được làm sập việc đánh giá lịch.
        self.assertTrue(is_within_schedule(schedule, at(2026, 9, 21, 10)))


class WithinScheduleTests(SimpleTestCase):
    def test_no_schedule_never_restricts(self):
        self.assertTrue(is_within_schedule(None, at(2026, 9, 21, 3)))
        self.assertTrue(is_within_schedule({'enabled': False}, at(2026, 9, 21, 3)))

    def test_inside_and_outside_office_hours(self):
        schedule = office_hours()
        # 2026-09-21 là Thứ Hai.
        self.assertTrue(is_within_schedule(schedule, at(2026, 9, 21, 9)))
        self.assertFalse(is_within_schedule(schedule, at(2026, 9, 21, 7, 59)))
        self.assertFalse(is_within_schedule(schedule, at(2026, 9, 21, 17, 30)))
        self.assertFalse(is_within_schedule(schedule, at(2026, 9, 21, 22)))

    def test_closed_day_is_always_outside(self):
        schedule = office_hours()
        # 2026-09-20 là Chủ Nhật, không có khung nào.
        self.assertFalse(is_within_schedule(schedule, at(2026, 9, 20, 10)))

    def test_split_shift_has_a_real_lunch_gap(self):
        schedule = normalize_schedule({
            'enabled': True,
            'windows': {'mon': [['08:00', '12:00'], ['13:30', '17:30']]},
        })
        self.assertTrue(is_within_schedule(schedule, at(2026, 9, 21, 11, 59)))
        self.assertFalse(is_within_schedule(schedule, at(2026, 9, 21, 12, 30)))
        self.assertTrue(is_within_schedule(schedule, at(2026, 9, 21, 14)))

    def test_overnight_window_spans_midnight(self):
        schedule = normalize_schedule({
            'enabled': True,
            'windows': {'mon': [['22:00', '02:00']]},
        })
        self.assertTrue(is_within_schedule(schedule, at(2026, 9, 21, 23)))
        # 01:00 sáng Thứ Ba vẫn thuộc khung mở từ tối Thứ Hai.
        self.assertTrue(is_within_schedule(schedule, at(2026, 9, 22, 1)))
        self.assertFalse(is_within_schedule(schedule, at(2026, 9, 22, 3)))

    def test_equal_start_and_end_means_all_day(self):
        schedule = normalize_schedule({
            'enabled': True,
            'windows': {'mon': [['00:00', '00:00']]},
        })
        self.assertTrue(is_within_schedule(schedule, at(2026, 9, 21, 3)))
        self.assertTrue(is_within_schedule(schedule, at(2026, 9, 21, 23, 59)))
        self.assertFalse(is_within_schedule(schedule, at(2026, 9, 22, 3)))

    def test_schedule_is_evaluated_in_its_own_timezone(self):
        schedule = office_hours(timezone='Asia/Ho_Chi_Minh')
        # 02:00 UTC Thứ Hai = 09:00 giờ Sài Gòn, tức là trong giờ.
        utc_moment = datetime(2026, 9, 21, 2, 0, tzinfo=ZoneInfo('UTC'))
        self.assertTrue(is_within_schedule(schedule, utc_moment))


class NextTransitionTests(SimpleTestCase):
    def test_reports_closing_time_while_open(self):
        moment, opening = next_transition(office_hours(), at(2026, 9, 21, 9))
        self.assertFalse(opening)
        self.assertEqual((moment.hour, moment.minute), (17, 30))
        self.assertEqual(moment.date(), at(2026, 9, 21, 9).date())

    def test_reports_reopening_time_while_closed(self):
        moment, opening = next_transition(office_hours(), at(2026, 9, 21, 22))
        self.assertTrue(opening)
        self.assertEqual((moment.hour, moment.minute), (8, 0))
        self.assertEqual(moment.date(), at(2026, 9, 22, 8).date())

    def test_skips_a_closed_sunday(self):
        # Tối Thứ Bảy: mốc mở kế tiếp phải là sáng Thứ Hai, không phải Chủ Nhật.
        moment, opening = next_transition(office_hours(), at(2026, 9, 19, 20))
        self.assertTrue(opening)
        self.assertEqual(moment.date(), at(2026, 9, 21, 8).date())

    def test_no_transition_when_unconfigured(self):
        self.assertIsNone(next_transition(None, at(2026, 9, 21, 9)))


@override_settings(DRAFT_REVIEW_ENABLED=True)
class ScheduleResolutionTests(SimpleTestCase):
    def test_page_schedule_overrides_workspace(self):
        company = Mock(metadata={'bot_schedule': office_hours()})
        page = Mock(
            company=company,
            metadata={'bot_schedule': normalize_schedule({
                'enabled': True,
                'windows': {'sun': [['09:00', '21:00']]},
            })},
        )
        resolved = resolve_bot_schedule(page=page)
        self.assertEqual(resolved['windows']['sun'], [['09:00', '21:00']])
        self.assertEqual(resolved['windows']['mon'], [])

    def test_workspace_schedule_applies_when_page_has_none(self):
        company = Mock(metadata={'bot_schedule': office_hours()})
        page = Mock(company=company, metadata={})
        # 2026-09-19 là Thứ Bảy, lịch workspace mở 08:00–12:00.
        self.assertFalse(schedule_forces_review(page=page, now=at(2026, 9, 19, 10)))
        self.assertTrue(schedule_forces_review(page=page, now=at(2026, 9, 21, 22)))

    def test_conversation_company_is_used_when_page_missing(self):
        company = Mock(metadata={'bot_schedule': office_hours()})
        conversation = Mock(company=company, metadata={})
        self.assertTrue(schedule_forces_review(conversation=conversation, now=at(2026, 9, 21, 22)))

    def test_unconfigured_never_forces_review(self):
        page = Mock(company=None, metadata={})
        self.assertFalse(schedule_forces_review(page=page, now=at(2026, 9, 21, 3)))


@override_settings(DRAFT_REVIEW_ENABLED=True)
class ScheduleStatusTests(SimpleTestCase):
    def test_unconfigured_status_reads_as_no_limit(self):
        status = schedule_status(page=Mock(company=None, metadata={}))
        self.assertFalse(status['configured'])
        self.assertTrue(status['within'])

    def test_open_status_names_the_closing_time(self):
        page = Mock(company=None, metadata={'bot_schedule': office_hours()})
        status = schedule_status(page=page, now=at(2026, 9, 21, 9))
        self.assertTrue(status['within'])
        self.assertIn('17:30', status['label'])

    def test_closed_status_names_the_reopening_time(self):
        page = Mock(company=None, metadata={'bot_schedule': office_hours()})
        status = schedule_status(page=page, now=at(2026, 9, 21, 22))
        self.assertFalse(status['within'])
        self.assertIn('08:00', status['label'])
        self.assertIn('duyệt', status['label'])


@override_settings(DRAFT_REVIEW_ENABLED=True, DRAFT_REVIEW_MODE_DEFAULT=False)
class ReviewModeFollowsScheduleTests(SimpleTestCase):
    def setUp(self):
        self.page = Mock(company=None, metadata={'bot_schedule': office_hours()})

    def test_in_hours_bot_answers_directly(self):
        self.assertFalse(review_mode_enabled(page=self.page, now=at(2026, 9, 21, 9)))

    def test_out_of_hours_falls_back_to_review(self):
        self.assertTrue(review_mode_enabled(page=self.page, now=at(2026, 9, 21, 22)))

    def test_schedule_overrides_an_explicit_review_off_flag(self):
        # Ngoài giờ phải duyệt kể cả khi cờ duyệt tin đang tắt — nếu không, lịch
        # chẳng chặn được gì.
        self.page.metadata['facebook_review_mode'] = False
        self.assertTrue(review_mode_enabled(page=self.page, now=at(2026, 9, 21, 22)))

    def test_configured_flag_ignores_the_clock(self):
        # Nút bấm trên giao diện phải phản ánh công tắc người dùng gạt, không
        # được nhảy theo giờ trong ngày.
        self.page.metadata['facebook_review_mode'] = False
        self.assertFalse(review_mode_configured(page=self.page))

    def test_explicit_review_flag_still_wins_in_hours(self):
        self.page.metadata['facebook_review_mode'] = True
        self.assertTrue(review_mode_enabled(page=self.page, now=at(2026, 9, 21, 9)))


class ExtraWindowTests(SimpleTestCase):
    """
    Khung giờ phát sinh: bật bot thêm cho một ngày cụ thể, ngoài lịch tuần.

    Ngày 05/10/2026 IRC cần bot chạy 14:30–22:00 chỉ riêng hôm đó; cách duy nhất
    lúc ấy là thêm vào "Thứ Hai" rồi hẹn cron gỡ ra, nếu không thì mọi thứ Hai
    sau đều lặp lại.
    """

    def _night_shift(self, extra):
        from datetime import date as _date, timedelta as _td  # noqa: F401
        return normalize_schedule({
            'enabled': True, 'timezone': 'Asia/Ho_Chi_Minh',
            'windows': {key: [['22:00', '08:00']] for key in ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')},
            'extra': extra,
        })

    def _future_day(self, days=30):
        from datetime import timedelta
        from django.utils import timezone as dj_tz
        return (dj_tz.localdate() + timedelta(days=days))

    def test_extra_window_opens_the_bot_only_on_that_date(self):
        day = self._future_day()
        schedule = self._night_shift([{'date': day.isoformat(), 'start': '14:30', 'end': '22:00', 'note': 'Người trực bận'}])
        self.assertTrue(is_within_schedule(schedule, at(day.year, day.month, day.day, 15)))
        self.assertFalse(is_within_schedule(schedule, at(day.year, day.month, day.day, 14, 29)))
        week_later = self._future_day(37)
        self.assertFalse(is_within_schedule(schedule, at(week_later.year, week_later.month, week_later.day, 15)))

    def test_overnight_extra_runs_into_the_next_morning(self):
        day = self._future_day()
        schedule = normalize_schedule({'enabled': True, 'windows': {}, 'extra': [{'date': day.isoformat(), 'start': '20:00', 'end': '02:00'}]})
        nxt = self._future_day(31)
        self.assertTrue(is_within_schedule(schedule, at(nxt.year, nxt.month, nxt.day, 1, 30)))
        self.assertFalse(is_within_schedule(schedule, at(nxt.year, nxt.month, nxt.day, 2, 30)))

    def test_status_names_the_extra_and_the_transitions(self):
        day = self._future_day()
        schedule = self._night_shift([{'date': day.isoformat(), 'start': '14:30', 'end': '22:00', 'note': 'Người trực bận'}])
        before = schedule_status(schedule=schedule, now=at(day.year, day.month, day.day, 13))
        self.assertFalse(before['within'])
        self.assertTrue(before['next_change_at'].startswith(f'{day.isoformat()}T14:30'))
        self.assertEqual(before['extra'][0]['state'], 'upcoming')
        self.assertEqual(before['extra_upcoming'], 1)
        during = schedule_status(schedule=schedule, now=at(day.year, day.month, day.day, 15))
        self.assertIn('khung phát sinh: Người trực bận', during['label'])
        # 22:00 khung phát sinh hết nhưng ca đêm bắt đầu: không có khoảng trống.
        self.assertIn('08:00', during['label'])

    def test_old_extras_are_pruned_and_invalid_ones_dropped(self):
        from datetime import timedelta
        from django.utils import timezone as dj_tz
        today = dj_tz.localdate()
        schedule = normalize_schedule({'enabled': True, 'windows': {'mon': [['08:00', '17:00']]}, 'extra': [
            {'date': (today - timedelta(days=10)).isoformat(), 'start': '08:00', 'end': '10:00'},
            {'date': today.isoformat(), 'start': '08:00', 'end': '10:00'},
            {'date': 'không phải ngày', 'start': '08:00', 'end': '10:00'},
            {'date': today.isoformat(), 'start': '25:00', 'end': '10:00'},
        ]})
        self.assertEqual([e['date'] for e in schedule['extra']], [today.isoformat()])

    def test_extra_alone_is_a_valid_schedule(self):
        day = self._future_day()
        schedule = normalize_schedule({'windows': {}, 'extra': [{'date': day.isoformat(), 'start': '09:00', 'end': '11:00'}]})
        self.assertTrue(schedule['enabled'])
        self.assertFalse(is_within_schedule(schedule, at(day.year, day.month, day.day, 12)))

    def test_invalid_extra_count(self):
        from core.bot_schedule import invalid_extra_count
        self.assertEqual(invalid_extra_count([{'date': '2026-10-05', 'start': '14:30', 'end': '22:00'}, {'date': '', 'start': '1', 'end': ''}, 'x']), 2)
        self.assertEqual(invalid_extra_count(None), 0)
