import logging
from django.core.management.base import BaseCommand
from django.utils import timezone

from core.zalo_models import ZaloOfficialAccount
from core.facebook_models import FacebookPage


logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Kiểm tra sức khỏe kết nối Zalo/Facebook: token hết hạn/revoke và cập nhật trạng thái"

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Chỉ báo cáo, không thay đổi dữ liệu",
        )

    def handle(self, *args, **options):
        dry_run = options.get("dry_run", False)
        now = timezone.now()

        self.stdout.write(self.style.NOTICE("🔎 Bắt đầu kiểm tra health Zalo/Facebook..."))

        zalo_summary = self._check_zalo_oas(dry_run=dry_run)
        fb_summary = self._check_facebook_pages(dry_run=dry_run)

        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("✅ Hoàn tất kiểm tra."))
        self.stdout.write(
            f"- Zalo OA: scanned={zalo_summary['scanned']}, active={zalo_summary['active']},"
            f" expired={zalo_summary['expired']}, revoked={zalo_summary['revoked']}, errors={zalo_summary['errors']}"
        )
        self.stdout.write(
            f"- Facebook Pages: scanned={fb_summary['scanned']}, active={fb_summary['active']},"
            f" expired={fb_summary['expired']}, revoked={fb_summary['revoked']}, errors={fb_summary['errors']}"
        )

    def _check_zalo_oas(self, dry_run: bool = False):
        scanned = active = expired = revoked = errors = 0

        for oa in ZaloOfficialAccount.objects.filter(is_active=True):
            scanned += 1
            try:
                token = oa.get_valid_token()
                if not token:
                    expired += 1
                    msg = f"Zalo OA {oa.oa_id}: token hết hạn hoặc không hợp lệ"
                    logger.warning(msg)
                    if not dry_run:
                        oa.status = "expired"
                        oa.save(update_fields=["status", "updated_at"])
                    continue

                # Gọi nhẹ để xác thực token còn dùng được
                ok = oa.sync_oa_info()
                if ok:
                    active += 1
                    logger.info(f"✅ Zalo OA {oa.oa_id}: token hợp lệ")
                else:
                    revoked += 1
                    logger.warning(f"⚠️ Zalo OA {oa.oa_id}: token có thể đã bị revoke/không hợp lệ")
                    if not dry_run:
                        oa.status = "revoked"
                        oa.is_active = False
                        oa.save(update_fields=["status", "is_active", "updated_at"])

            except Exception as e:
                errors += 1
                logger.exception(f"❌ Lỗi khi kiểm tra Zalo OA {oa.oa_id}: {e}")

        return {
            "scanned": scanned,
            "active": active,
            "expired": expired,
            "revoked": revoked,
            "errors": errors,
        }

    def _check_facebook_pages(self, dry_run: bool = False):
        scanned = active = expired = revoked = errors = 0

        for page in FacebookPage.objects.filter(is_active=True):
            scanned += 1
            try:
                token = page.get_valid_token()
                if not token:
                    expired += 1
                    msg = f"Facebook Page {page.page_id}: token hết hạn hoặc không hợp lệ"
                    logger.warning(msg)
                    if not dry_run:
                        page.status = "expired"
                        page.save(update_fields=["status", "updated_at"])
                    continue

                # Gọi nhẹ để xác thực token còn dùng được
                ok = page.sync_page_info()
                if ok:
                    active += 1
                    logger.info(f"✅ Facebook Page {page.page_id}: token hợp lệ")
                else:
                    revoked += 1
                    logger.warning(f"⚠️ Facebook Page {page.page_id}: token có thể đã bị revoke/không hợp lệ")
                    if not dry_run:
                        page.status = "revoked"
                        page.is_active = False
                        page.save(update_fields=["status", "is_active", "updated_at"])

            except Exception as e:
                errors += 1
                logger.exception(f"❌ Lỗi khi kiểm tra Facebook Page {page.page_id}: {e}")

        return {
            "scanned": scanned,
            "active": active,
            "expired": expired,
            "revoked": revoked,
            "errors": errors,
        }


