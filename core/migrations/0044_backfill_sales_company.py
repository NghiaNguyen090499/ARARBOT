"""
Gán company cho dữ liệu Sales legacy (SalesCustomer, SalesLead).

Module Sales trước đây không có ranh giới tenant: mọi tài khoản đã đăng nhập
đọc/ghi được toàn bộ hồ sơ khách và lead. Sau khi thêm FK ``company``
(migration 0043), ``core.company_scope.scope_queryset`` bắt đầu lọc - và vì nó
fail-closed, bản ghi còn ``company_id = NULL`` sẽ vô hình với mọi user thường.

Các tín hiệu được dùng, theo thứ tự an toàn:
1. ``SalesLead.conversation.company_id`` - hội thoại đã được scope từ 0036/0042.
2. ``SalesCustomer`` ← company duy nhất trong các lead của chính khách đó.
3. ``SalesLead`` còn trống ← company của hồ sơ khách.
4. Company duy nhất đã tồn tại tại thời điểm bản ghi được tạo.

Không suy ra được duy nhất thì giữ NULL (fail closed), không đoán. Phần còn lại
được gán tường minh bằng ``manage.py backfill_sales_company --company-code``.
"""

from collections import defaultdict

from django.db import migrations

BATCH_SIZE = 1000


def _company_at_time(Company, created_at):
    """Company duy nhất đã tồn tại khi bản ghi được tạo, nếu có."""
    if not created_at:
        return None
    company_ids = list(
        Company.objects.filter(created_at__lte=created_at)
        .order_by("created_at")
        .values_list("id", flat=True)[:2]
    )
    return company_ids[0] if len(company_ids) == 1 else None


def _bulk_company_update(model, objects):
    for start in range(0, len(objects), BATCH_SIZE):
        model.objects.bulk_update(objects[start:start + BATCH_SIZE], ["company"])


def backfill(apps, schema_editor):
    Company = apps.get_model("core", "Company")
    SalesCustomer = apps.get_model("core", "SalesCustomer")
    SalesLead = apps.get_model("core", "SalesLead")

    # --- 1. Lead lấy company từ hội thoại đã được scope -------------------
    conversation_company = dict(
        SalesLead.objects.filter(
            company__isnull=True, conversation__isnull=False
        ).values_list("conversation_id", "conversation__company_id")
    )
    lead_updates = []
    for lead in SalesLead.objects.filter(
        company__isnull=True, conversation__isnull=False
    ).only("id", "conversation_id"):
        company_id = conversation_company.get(lead.conversation_id)
        if company_id:
            lead.company_id = company_id
            lead_updates.append(lead)
    _bulk_company_update(SalesLead, lead_updates)

    # --- 2. Hồ sơ khách lấy company duy nhất trong các lead của mình ------
    customer_companies = defaultdict(set)
    for customer_id, company_id in SalesLead.objects.filter(
        company__isnull=False
    ).values_list("customer_id", "company_id"):
        customer_companies[customer_id].add(company_id)

    customer_updates = []
    for customer in SalesCustomer.objects.filter(company__isnull=True).only(
        "id", "created_at"
    ):
        candidates = customer_companies.get(customer.id, set())
        company_id = next(iter(candidates)) if len(candidates) == 1 else None
        if company_id is None:
            company_id = _company_at_time(Company, customer.created_at)
        if company_id:
            customer.company_id = company_id
            customer_updates.append(customer)
    _bulk_company_update(SalesCustomer, customer_updates)

    # --- 3./4. Lead còn trống lấy từ hồ sơ khách, rồi tới fallback --------
    customer_company = dict(
        SalesCustomer.objects.filter(company__isnull=False).values_list(
            "id", "company_id"
        )
    )
    lead_updates = []
    for lead in SalesLead.objects.filter(company__isnull=True).only(
        "id", "customer_id", "created_at"
    ):
        company_id = customer_company.get(lead.customer_id)
        if company_id is None:
            company_id = _company_at_time(Company, lead.created_at)
        if company_id:
            lead.company_id = company_id
            lead_updates.append(lead)
    _bulk_company_update(SalesLead, lead_updates)


def noop_reverse(apps, schema_editor):
    """Không xoá owner đã phục hồi khi rollback."""


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0043_sales_company_scope"),
    ]

    operations = [
        migrations.RunPython(backfill, noop_reverse),
    ]
