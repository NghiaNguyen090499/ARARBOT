"""
Gán tường minh company cho dữ liệu Sales còn trống sau migration 0044.

Migration tự suy được phần lớn, nhưng bản ghi không có hội thoại và được tạo
khi hệ thống đã có nhiều công ty thì không thể đoán an toàn. Dùng lệnh này để
chỉ định chủ sở hữu.

    manage.py backfill_sales_company --company-code MOBILECITY --dry-run
    manage.py backfill_sales_company --company-code MOBILECITY
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

BATCH_SIZE = 1000


class Command(BaseCommand):
    help = "Gán company cho SalesCustomer/SalesLead còn thiếu (company IS NULL)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--company-code",
            dest="company_code",
            help="Mã công ty (Company.code) sẽ nhận các bản ghi chưa có chủ.",
        )
        parser.add_argument(
            "--company-slug",
            dest="company_slug",
            help="Thay cho --company-code: chọn công ty theo slug.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Chỉ báo cáo, không ghi dữ liệu.",
        )

    def handle(self, *args, **options):
        from core.admin_models import Company
        from core.sales_models import SalesCustomer, SalesLead

        orphan_customers = SalesCustomer.objects.filter(company__isnull=True)
        orphan_leads = SalesLead.objects.filter(company__isnull=True)
        customer_count = orphan_customers.count()
        lead_count = orphan_leads.count()

        self.stdout.write(
            f"Chưa có company: {customer_count} SalesCustomer, {lead_count} SalesLead"
        )
        if not customer_count and not lead_count:
            self.stdout.write(self.style.SUCCESS("Không còn bản ghi nào cần gán."))
            return

        code = (options.get("company_code") or "").strip()
        slug = (options.get("company_slug") or "").strip()
        if not code and not slug:
            self.stdout.write(
                self.style.WARNING(
                    "Chưa chọn công ty. Chạy lại với --company-code <CODE> "
                    "(hoặc --company-slug) để gán. Danh sách công ty đang hoạt động:"
                )
            )
            for company in Company.objects.filter(is_active=True).order_by("name"):
                self.stdout.write(f"  {company.code:24} {company.slug:24} {company.name}")
            return

        lookup = {"code": code} if code else {"slug": slug}
        company = Company.objects.filter(is_active=True, **lookup).first()
        if company is None:
            raise CommandError(
                f"Không tìm thấy công ty đang hoạt động với {lookup}."
            )

        if options["dry_run"]:
            self.stdout.write(
                self.style.WARNING(
                    f"[dry-run] Sẽ gán {customer_count} SalesCustomer và "
                    f"{lead_count} SalesLead cho {company.name} ({company.code})."
                )
            )
            return

        with transaction.atomic():
            updated_customers = orphan_customers.update(company=company)
            updated_leads = orphan_leads.update(company=company)

        self.stdout.write(
            self.style.SUCCESS(
                f"Đã gán {updated_customers} SalesCustomer và {updated_leads} "
                f"SalesLead cho {company.name} ({company.code})."
            )
        )
