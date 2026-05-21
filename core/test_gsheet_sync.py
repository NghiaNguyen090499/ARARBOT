from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import call, patch

import requests
from django.test import SimpleTestCase
from django.utils import timezone

from core import gsheet_sync
from core.sales_models import SalesCustomer


class GSheetSyncTests(SimpleTestCase):
    def setUp(self):
        super().setUp()
        self.tempdir = TemporaryDirectory()
        self.runtime_dir = Path(self.tempdir.name)

    def tearDown(self):
        self.tempdir.cleanup()
        super().tearDown()

    def test_start_sheet_targets_background_enqueues_celery_job(self):
        with (
            patch.object(gsheet_sync, "GSHEET_SYNC_STATUS_DIR", self.runtime_dir),
            patch.object(gsheet_sync, "GSHEET_SYNC_TASK_SOFT_TIME_LIMIT", 600),
            patch.object(gsheet_sync, "GSHEET_SYNC_TASK_TIME_LIMIT", 660),
            patch(
                "core.tasks.run_gsheet_sync_job_task.apply_async",
                return_value=SimpleNamespace(id="task-123"),
            ) as mocked_apply_async,
        ):
            result = gsheet_sync.start_sheet_targets_background()
            status = gsheet_sync.get_sheet_targets_sync_status()

        self.assertTrue(result["ok"])
        self.assertTrue(result["started"])
        self.assertEqual(result["task_id"], "task-123")
        self.assertEqual(status["state"], "queued")
        self.assertEqual(status["job_id"], result["job_id"])
        mocked_apply_async.assert_called_once_with(
            args=["targets", result["job_id"]],
            kwargs={"include_missing_backfill": True},
            queue=gsheet_sync.GSHEET_SYNC_QUEUE,
            soft_time_limit=600,
            time_limit=660,
        )

    def test_start_daily_sync_background_can_skip_backfill_when_enqueued(self):
        with (
            patch.object(gsheet_sync, "GSHEET_SYNC_STATUS_DIR", self.runtime_dir),
            patch.object(gsheet_sync, "GSHEET_DAILY_WEBAPP_URL", "https://example.com/daily"),
            patch(
                "core.tasks.run_gsheet_sync_job_task.apply_async",
                return_value=SimpleNamespace(id="task-daily"),
            ) as mocked_apply_async,
        ):
            result = gsheet_sync.start_daily_sync_background(include_missing_backfill=False)

        self.assertTrue(result["ok"])
        self.assertTrue(result["started"])
        mocked_apply_async.assert_called_once_with(
            args=["daily", result["job_id"]],
            kwargs={"include_missing_backfill": False},
            queue=gsheet_sync.GSHEET_SYNC_QUEUE,
            soft_time_limit=gsheet_sync.GSHEET_SYNC_TASK_SOFT_TIME_LIMIT,
            time_limit=gsheet_sync.GSHEET_SYNC_TASK_TIME_LIMIT,
        )

    def test_run_sync_job_marks_scope_completed(self):
        sync_result = {
            "ok": True,
            "message": "Master: 2 KH | Daily: 2026_04_02 / 1 KH",
            "master": {"ok": True, "rows": 2},
            "daily": {"ok": True, "rows": 1, "sheet_name": "2026_04_02"},
        }

        with (
            patch.object(gsheet_sync, "GSHEET_SYNC_STATUS_DIR", self.runtime_dir),
            patch.object(gsheet_sync, "sync_all_customers_to_sheet_targets", return_value=sync_result),
        ):
            result = gsheet_sync._run_sync_job("targets", "job-1", task_id="task-1")
            status = gsheet_sync.get_sheet_targets_sync_status()

        self.assertEqual(result, sync_result)
        self.assertEqual(status["state"], "completed")
        self.assertEqual(status["task_id"], "task-1")
        self.assertEqual(status["result"], sync_result)

    def test_start_daily_sync_background_skips_when_daily_url_missing(self):
        with (
            patch.object(gsheet_sync, "GSHEET_SYNC_STATUS_DIR", self.runtime_dir),
            patch.object(gsheet_sync, "GSHEET_DAILY_WEBAPP_URL", ""),
        ):
            result = gsheet_sync.start_daily_sync_background()
            status = gsheet_sync.get_daily_sync_status()

        self.assertTrue(result["ok"])
        self.assertTrue(result["skipped"])
        self.assertEqual(status["state"], "skipped")

    def test_select_daily_sheet_names_to_sync_backfills_missing_days(self):
        selected = gsheet_sync._select_daily_sheet_names_to_sync(
            available_sheet_names={"2026_04_01", "2026_04_02", "2026_04_03"},
            existing_sheet_names={"2026-04-01"},
            dirty_sheet_names={"2026_04_03"},
            target_sheet_name="2026_04_03",
        )

        self.assertEqual(selected, ["2026_04_03", "2026_04_02"])

    def test_select_daily_sheet_names_prioritizes_target_day_before_old_backfill(self):
        selected = gsheet_sync._select_daily_sheet_names_to_sync(
            available_sheet_names={"2026_03_16", "2026_03_17", "2026_04_04"},
            existing_sheet_names={"2026_03_15"},
            dirty_sheet_names={"2026_03_16"},
            target_sheet_name="2026_04_04",
        )

        self.assertEqual(selected, ["2026_04_04", "2026_03_17", "2026_03_16"])

    def test_select_daily_sheet_names_without_backfill_keeps_target_and_dirty_only(self):
        selected = gsheet_sync._select_daily_sheet_names_to_sync(
            available_sheet_names={"2026_03_16", "2026_03_17", "2026_04_04"},
            existing_sheet_names={"2026_03_15"},
            dirty_sheet_names={"2026_03_16"},
            target_sheet_name="2026_04_04",
            include_missing_backfill=False,
        )

        self.assertEqual(selected, ["2026_04_04", "2026_03_16"])

    def test_normalize_daily_sheet_name_accepts_legacy_hyphen_format(self):
        self.assertEqual(gsheet_sync._normalize_daily_sheet_name("2026-04-03"), "2026_04_03")
        self.assertEqual(gsheet_sync._normalize_daily_sheet_name("2026_04_03"), "2026_04_03")

    def test_get_last_successful_daily_sync_at_prefers_targets_status(self):
        with patch.object(
            gsheet_sync,
            "get_sync_status",
            side_effect=[
                {"state": "idle"},
                {
                    "state": "completed",
                    "finished_at": "2026-04-03T05:00:00+00:00",
                    "result": {"daily": {"ok": True, "sheet_name": "2026_04_03"}},
                },
            ],
        ):
            last_sync = gsheet_sync._get_last_successful_daily_sync_at()

        self.assertIsNotNone(last_sync)
        self.assertEqual(last_sync.isoformat(), "2026-04-03T05:00:00+00:00")

    def test_normalize_store_accepts_city_level_values(self):
        self.assertEqual(SalesCustomer.normalize_store("Hà Nội"), "ha_noi")
        self.assertEqual(SalesCustomer.normalize_store("HN"), "ha_noi")
        self.assertEqual(SalesCustomer.normalize_store("Cầu Giấy, Hà Nội"), "cau_giay")

    def test_get_daily_sheet_name_uses_last_contact_day(self):
        tz = timezone.get_current_timezone()
        customer = SimpleNamespace(
            created_at=timezone.make_aware(datetime(2026, 4, 1, 9, 0), tz),
            last_contact_at=timezone.make_aware(datetime(2026, 4, 9, 11, 30), tz),
            updated_at=timezone.make_aware(datetime(2026, 4, 9, 11, 31), tz),
        )

        self.assertEqual(gsheet_sync._get_daily_sheet_name(customer), "2026_04_09")

    def test_sync_customer_to_sheet_normalizes_phone_for_upsert_key(self):
        customer = SimpleNamespace(id="cust-1", phone="+84 912.345.678")

        with (
            patch.object(gsheet_sync, "GSHEET_WEBAPP_URL", "https://example.com/master"),
            patch.object(gsheet_sync, "GSHEET_DAILY_WEBAPP_URL", ""),
            patch.object(gsheet_sync, "GSHEET_UPSERT_TIMEOUT_SECONDS", 20),
            patch.object(gsheet_sync, "_customer_to_row", return_value=["row"]),
            patch.object(gsheet_sync, "_customer_to_compact_row", return_value=["compact-row"]),
            patch.object(gsheet_sync, "_get_latest_leads_by_customer_ids", return_value={}),
            patch.object(gsheet_sync, "_get_compact_sheet_day_name", return_value="2026_04_09"),
            patch.object(gsheet_sync, "_get_current_daily_sheet_name", return_value="2026_04_09"),
            patch.object(gsheet_sync, "_post_to_gsheet", return_value={"ok": True}) as mocked_post,
        ):
            ok = gsheet_sync.sync_customer_to_sheet(customer)

        self.assertTrue(ok)
        self.assertEqual(mocked_post.call_count, 3)
        mocked_post.assert_has_calls(
            [
                call(
                    {
                        "action": "upsert",
                        "phone": "0912345678",
                        "customer_id": "cust-1",
                        "row": ["row"],
                        "headers": gsheet_sync.HEADERS,
                        "sheet_name": "KhachHang",
                    },
                    timeout=20,
                    webapp_url=None,
                ),
                call(
                    {
                        "action": "upsert",
                        "phone": "0912345678",
                        "customer_id": "cust-1",
                        "row": ["compact-row"],
                        "headers": gsheet_sync.COMPACT_HEADERS,
                        "sheet_name": f"{gsheet_sync.GSHEET_COMPACT_SHEET_NAME}_2026_04_09",
                    },
                    timeout=20,
                    webapp_url=None,
                ),
                call(
                    {
                        "action": "upsert",
                        "phone": "0912345678",
                        "customer_id": "cust-1",
                        "row": ["compact-row"],
                        "headers": gsheet_sync.COMPACT_HEADERS,
                        "sheet_name": gsheet_sync.GSHEET_COMPACT_SHEET_NAME,
                    },
                    timeout=20,
                    webapp_url=None,
                ),
            ]
        )

    def test_sync_customer_to_sheet_retries_transient_timeout(self):
        customer = SimpleNamespace(id="cust-1", phone="0902263622")

        with (
            patch.object(gsheet_sync, "GSHEET_WEBAPP_URL", "https://example.com/master"),
            patch.object(gsheet_sync, "GSHEET_DAILY_WEBAPP_URL", ""),
            patch.object(gsheet_sync, "GSHEET_UPSERT_TIMEOUT_SECONDS", 20),
            patch.object(gsheet_sync, "GSHEET_UPSERT_MAX_ATTEMPTS", 2),
            patch.object(gsheet_sync, "GSHEET_UPSERT_RETRY_DELAY_SECONDS", 0),
            patch.object(gsheet_sync, "_customer_to_row", return_value=["row"]),
            patch.object(gsheet_sync, "_customer_to_compact_row", return_value=["compact-row"]),
            patch.object(gsheet_sync, "_get_latest_leads_by_customer_ids", return_value={}),
            patch.object(gsheet_sync, "_get_compact_sheet_day_name", return_value="2026_04_09"),
            patch.object(gsheet_sync, "_get_current_daily_sheet_name", return_value="2026_04_09"),
            patch.object(
                gsheet_sync,
                "_post_to_gsheet",
                side_effect=[
                    requests.exceptions.Timeout("boom"),
                    {"ok": True},
                    {"ok": True},
                    {"ok": True},
                ],
            ) as mocked_post,
        ):
            ok = gsheet_sync.sync_customer_to_sheet(customer)

        self.assertTrue(ok)
        self.assertEqual(mocked_post.call_count, 4)

    def test_sync_customer_to_sheet_updates_daily_workbook_from_activity_snapshot(self):
        customer = SimpleNamespace(
            id="cust-1",
            phone="0902263622",
            created_at=timezone.make_aware(datetime(2026, 4, 1, 9, 0)),
            last_contact_at=timezone.make_aware(datetime(2026, 4, 9, 11, 57)),
            updated_at=timezone.make_aware(datetime(2026, 4, 9, 11, 58)),
        )
        daily_activity = SimpleNamespace(
            activity_date=date(2026, 4, 1),
            activity_at=timezone.make_aware(datetime(2026, 4, 1, 9, 0)),
        )
        daily_payload = {
            "action": "upsert_daily_customer",
            "phone": "0902263622",
            "customer_id": "cust-1",
            "headers": gsheet_sync.HEADERS,
            "summary_sheet_name": gsheet_sync.GSHEET_DAILY_SUMMARY_SHEET_NAME,
            "sheet_name": "2026_04_01",
            "phone_column_index": gsheet_sync.GSHEET_PHONE_COLUMN_INDEX,
            "row": ["day-row"],
            "group_by": gsheet_sync.GSHEET_DAILY_GROUP_BY,
        }

        with (
            patch.object(gsheet_sync, "GSHEET_WEBAPP_URL", "https://example.com/master"),
            patch.object(gsheet_sync, "GSHEET_DAILY_WEBAPP_URL", "https://example.com/daily"),
            patch.object(gsheet_sync, "GSHEET_UPSERT_TIMEOUT_SECONDS", 20),
            patch.object(gsheet_sync, "_customer_to_row", return_value=["row"]),
            patch.object(gsheet_sync, "_customer_to_compact_row", return_value=["compact-row"]),
            patch.object(gsheet_sync, "_get_latest_leads_by_customer_ids", return_value={}),
            patch.object(gsheet_sync, "_get_compact_sheet_day_name", return_value="2026_04_09"),
            patch.object(gsheet_sync, "_get_current_daily_sheet_name", return_value="2026_04_09"),
            patch.object(gsheet_sync, "record_customer_daily_activity", return_value=daily_activity) as mocked_record,
            patch.object(gsheet_sync, "_build_daily_customer_payload", return_value=daily_payload) as mocked_build,
            patch.object(gsheet_sync, "_post_to_gsheet", return_value={"ok": True}) as mocked_post,
        ):
            ok = gsheet_sync.sync_customer_to_sheet(customer)

        self.assertTrue(ok)
        self.assertEqual(mocked_post.call_count, 4)
        mocked_record.assert_called_once_with(customer)
        mocked_build.assert_called_once_with(customer, daily_activity=daily_activity)
        self.assertEqual(
            mocked_post.call_args_list[-1],
            call(
                daily_payload,
                timeout=20,
                webapp_url="https://example.com/daily",
            ),
        )

    def test_customer_to_compact_row_uses_compact_format(self):
        customer = SimpleNamespace(
            id="cust-1",
            name="Huy Thang",
            product_interest_latest="iPhone 12 Pro",
            preferred_store="ha_noi",
            last_contact_at=timezone.make_aware(datetime(2026, 4, 9, 11, 57)),
            intent_detail_latest="Khách muốn biết giá thay mặt lưng sau iPhone 12 Pro",
            intent_latest="DICH_VU",
            need_type_latest="hoi_gia",
            get_preferred_store_display=lambda: "Hà Nội",
        )
        lead = SimpleNamespace(
            status="new",
            get_status_display=lambda: "Mới",
            need_type="inquiry",
            customer_need_detail="Khách muốn hỏi giá mặt lưng sau iPhone 12 Pro",
            product_interest_text="iPhone 12 Pro",
        )

        row = gsheet_sync._customer_to_compact_row(customer, latest_lead=lead)

        self.assertEqual(row[0], "11:57")
        self.assertEqual(row[2], "iPhone 12 Pro")
        self.assertEqual(row[3], "Hà Nội")
        self.assertEqual(row[4], "Sửa chữa")
        self.assertEqual(row[6], "Chưa liên hệ")

    def test_enqueue_customer_sync_uses_realtime_queue(self):
        with (
            patch.object(gsheet_sync, "GSHEET_WEBAPP_URL", "https://example.com/master"),
            patch.object(gsheet_sync, "GSHEET_REALTIME_SYNC_QUEUE", "gsheet_sync_realtime"),
            patch("core.tasks.sync_sales_customer_to_gsheet_task.apply_async") as mocked_apply_async,
        ):
            queued = gsheet_sync.enqueue_customer_sync("cust-1")

        self.assertTrue(queued)
        mocked_apply_async.assert_called_once_with(
            args=["cust-1"],
            queue="gsheet_sync_realtime",
        )

    def test_sync_all_customers_to_daily_sheet_backfills_missing_and_dirty_days(self):
        class FakeCustomerQuerySet:
            def __init__(self, items):
                self.items = list(items)

            def order_by(self, *args, **kwargs):
                return list(self.items)

        class FakeCustomerManager:
            def __init__(self, items):
                self.items = list(items)

            def all(self):
                return FakeCustomerQuerySet(self.items)

        class FakeActivityManager:
            def __init__(self, items):
                self.items = list(items)

            def select_related(self, *args, **kwargs):
                return self

            def order_by(self, *args, **kwargs):
                return list(self.items)

        tz = timezone.get_current_timezone()
        base = timezone.make_aware(datetime(2026, 4, 3, 9, 0), tz)
        customers = [
            SimpleNamespace(label="summary-returning"),
            SimpleNamespace(label="summary-today"),
        ]
        activities = [
            SimpleNamespace(
                activity_date=date(2026, 4, 1),
                activity_at=base - timedelta(days=2),
                updated_at=base - timedelta(minutes=5),
                created_at=base - timedelta(days=2),
                label="dirty-old-day",
                customer=customers[0],
            ),
            SimpleNamespace(
                activity_date=date(2026, 4, 2),
                activity_at=base - timedelta(days=1),
                updated_at=base - timedelta(days=1),
                created_at=base - timedelta(days=1),
                label="missing-day",
                customer=customers[0],
            ),
            SimpleNamespace(
                activity_date=date(2026, 4, 3),
                activity_at=base,
                updated_at=base,
                created_at=base,
                label="today",
                customer=customers[1],
            ),
        ]

        called_sheet_names = []
        called_group_by = []

        def fake_post(payload, timeout=15, webapp_url=None):
            called_sheet_names.append(payload["sheet_name"])
            called_group_by.append(payload["group_by"])
            return {"ok": True, "sheet_name": payload["sheet_name"], "rows": len(payload["rows"])}

        with (
            patch.object(gsheet_sync, "GSHEET_DAILY_WEBAPP_URL", "https://example.com/daily"),
            patch.object(gsheet_sync, "_get_current_daily_sheet_name", return_value="2026_04_03"),
            patch.object(gsheet_sync, "_get_existing_daily_sheet_names", return_value={"2026-04-01"}),
            patch.object(
                gsheet_sync,
                "_get_last_successful_daily_sync_at",
                return_value=base - timedelta(hours=1),
            ),
            patch.object(gsheet_sync, "_customer_to_row", side_effect=lambda customer: [customer.label]),
            patch.object(gsheet_sync, "_daily_activity_to_row", side_effect=lambda activity: [activity.label]),
            patch.object(gsheet_sync, "_post_to_gsheet", side_effect=fake_post),
            patch("core.sales_models.SalesCustomer.objects", FakeCustomerManager(customers)),
            patch("core.sales_models.SalesCustomerDailyActivity.objects", FakeActivityManager(activities)),
        ):
            result = gsheet_sync.sync_all_customers_to_daily_sheet()

        self.assertTrue(result["ok"])
        self.assertEqual(result["sheet_names"], ["2026_04_03", "2026_04_02", "2026_04_01"])
        self.assertEqual(result["daily_sheets"], 3)
        self.assertEqual(result["rows"], 3)
        self.assertEqual(called_sheet_names, ["2026_04_03", "2026_04_02", "2026_04_01"])
        self.assertEqual(called_group_by, [gsheet_sync.GSHEET_DAILY_GROUP_BY] * 3)

    def test_sync_all_customers_to_daily_sheet_full_refresh_rebuilds_workbook(self):
        class FakeCustomerQuerySet:
            def __init__(self, items):
                self.items = list(items)

            def order_by(self, *args, **kwargs):
                return list(self.items)

        class FakeCustomerManager:
            def __init__(self, items):
                self.items = list(items)

            def all(self):
                return FakeCustomerQuerySet(self.items)

        class FakeActivityManager:
            def __init__(self, items):
                self.items = list(items)

            def select_related(self, *args, **kwargs):
                return self

            def order_by(self, *args, **kwargs):
                return list(self.items)

        tz = timezone.get_current_timezone()
        customers = [
            SimpleNamespace(
                label="summary-returning",
            ),
            SimpleNamespace(
                label="summary-today",
            ),
        ]
        activities = [
            SimpleNamespace(
                activity_date=date(2026, 4, 1),
                activity_at=timezone.make_aware(datetime(2026, 4, 1, 9, 0), tz),
                updated_at=timezone.make_aware(datetime(2026, 4, 1, 9, 5), tz),
                created_at=timezone.make_aware(datetime(2026, 4, 1, 9, 0), tz),
                label="day-01-returning",
                customer=customers[0],
            ),
            SimpleNamespace(
                activity_date=date(2026, 4, 9),
                activity_at=timezone.make_aware(datetime(2026, 4, 9, 9, 0), tz),
                updated_at=timezone.make_aware(datetime(2026, 4, 9, 9, 5), tz),
                created_at=timezone.make_aware(datetime(2026, 4, 9, 9, 0), tz),
                label="day-09-returning",
                customer=customers[0],
            ),
            SimpleNamespace(
                activity_date=date(2026, 4, 10),
                activity_at=timezone.make_aware(datetime(2026, 4, 10, 9, 0), tz),
                updated_at=timezone.make_aware(datetime(2026, 4, 10, 9, 5), tz),
                created_at=timezone.make_aware(datetime(2026, 4, 10, 9, 0), tz),
                label="day-10-today",
                customer=customers[1],
            ),
        ]

        captured_payload = {}

        def fake_post(payload, timeout=15, webapp_url=None):
            captured_payload["payload"] = payload
            captured_payload["timeout"] = timeout
            captured_payload["webapp_url"] = webapp_url
            return {"ok": True}

        with (
            patch.object(gsheet_sync, "GSHEET_DAILY_WEBAPP_URL", "https://example.com/daily"),
            patch.object(gsheet_sync, "_get_current_daily_sheet_name", return_value="2026_04_10"),
            patch.object(gsheet_sync, "_customer_to_row", side_effect=lambda customer: [customer.label]),
            patch.object(gsheet_sync, "_daily_activity_to_row", side_effect=lambda activity: [activity.label]),
            patch.object(gsheet_sync, "_post_to_gsheet", side_effect=fake_post),
            patch("core.sales_models.SalesCustomer.objects", FakeCustomerManager(customers)),
            patch("core.sales_models.SalesCustomerDailyActivity.objects", FakeActivityManager(activities)),
        ):
            result = gsheet_sync.sync_all_customers_to_daily_sheet(full_refresh=True)

        self.assertTrue(result["ok"])
        self.assertEqual(result["action"], "sync_daily_workbook")
        self.assertEqual(result["sheet_names"], ["2026_04_10", "2026_04_09", "2026_04_01"])
        self.assertEqual(result["rows"], 3)
        self.assertEqual(captured_payload["timeout"], gsheet_sync.GSHEET_DAILY_FULL_SYNC_TIMEOUT_SECONDS)
        self.assertEqual(captured_payload["webapp_url"], "https://example.com/daily")
        self.assertEqual(
            captured_payload["payload"],
            {
                "action": "sync_daily_workbook",
                "headers": gsheet_sync.HEADERS,
                "summary_sheet_name": gsheet_sync.GSHEET_DAILY_SUMMARY_SHEET_NAME,
                "summary_rows": [["summary-returning"], ["summary-today"]],
                "daily_sheets": [
                    {"sheet_name": "2026_04_10", "rows": [["day-10-today"]]},
                    {"sheet_name": "2026_04_09", "rows": [["day-09-returning"]]},
                    {"sheet_name": "2026_04_01", "rows": [["day-01-returning"]]},
                ],
                "group_by": gsheet_sync.GSHEET_DAILY_GROUP_BY,
            },
        )

    def test_sync_sheet_targets_rebuilds_daily_workbook(self):
        with patch.object(gsheet_sync, "sync_all_customers_to_sheet", return_value={"ok": True, "rows": 10}), patch.object(
            gsheet_sync,
            "sync_all_customers_to_daily_sheet",
            return_value={"ok": True, "sheet_name": "2026_04_04", "rows": 5},
        ) as mocked_daily:
            result = gsheet_sync.sync_all_customers_to_sheet_targets()

        mocked_daily.assert_called_once_with(
            include_missing_backfill=True,
            full_refresh=True,
        )
        self.assertTrue(result["ok"])
