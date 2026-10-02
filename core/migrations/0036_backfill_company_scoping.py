"""
Gán công ty cho dữ liệu đã tồn tại trước khi có multi-tenant scoping.

Thứ tự suy ra công ty cho một Conversation:
1. Kênh kết nối đang phục vụ hội thoại (FacebookPage / ZaloOfficialAccount)
   khớp theo channel + user/page id trong session_id.
2. Công ty duy nhất trong hệ thống, nếu chỉ có một.
3. Công ty mặc định (slug 'mobilecity'), nếu tồn tại.

Message / Customer lấy theo Conversation. BotConfig / BotDocument dùng cùng
công ty fallback vì trước đây chúng là cấu hình dùng chung.

Migration chạy được nhiều lần: chỉ ghi vào các hàng còn company IS NULL.
"""
from django.db import migrations

BATCH_SIZE = 2000


def _fallback_company(apps):
    Company = apps.get_model('core', 'Company')
    companies = list(Company.objects.all()[:2])
    if len(companies) == 1:
        return companies[0]
    return Company.objects.filter(slug='mobilecity').first()


def _company_by_facebook_page(apps):
    """page_id -> company_id, để map hội thoại facebook."""
    FacebookPage = apps.get_model('core', 'FacebookPage')
    return {
        str(page_id): company_id
        for page_id, company_id in FacebookPage.objects.exclude(company__isnull=True).values_list(
            'page_id', 'company_id'
        )
    }


def _company_by_zalo_oa(apps):
    ZaloOfficialAccount = apps.get_model('core', 'ZaloOfficialAccount')
    return {
        str(oa_id): company_id
        for oa_id, company_id in ZaloOfficialAccount.objects.exclude(company__isnull=True).values_list(
            'oa_id', 'company_id'
        )
    }


def backfill(apps, schema_editor):
    Conversation = apps.get_model('core', 'Conversation')
    Message = apps.get_model('core', 'Message')
    Customer = apps.get_model('core', 'Customer')
    BotConfig = apps.get_model('core', 'BotConfig')
    BotDocument = apps.get_model('core', 'BotDocument')

    fallback = _fallback_company(apps)
    fallback_id = fallback.id if fallback else None

    facebook_pages = _company_by_facebook_page(apps)
    zalo_oas = _company_by_zalo_oa(apps)

    # --- Conversation ---
    updates = []
    for conversation in Conversation.objects.filter(company__isnull=True).iterator(
        chunk_size=BATCH_SIZE
    ):
        company_id = None

        # metadata của webhook thường mang page_id / oa_id đang nhận tin.
        metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
        for key in ('page_id', 'recipient_id'):
            candidate = metadata.get(key)
            if candidate and str(candidate) in facebook_pages:
                company_id = facebook_pages[str(candidate)]
                break
        if company_id is None:
            for key in ('oa_id', 'app_id'):
                candidate = metadata.get(key)
                if candidate and str(candidate) in zalo_oas:
                    company_id = zalo_oas[str(candidate)]
                    break

        if company_id is None:
            company_id = fallback_id

        if company_id is None:
            continue

        conversation.company_id = company_id
        updates.append(conversation)
        if len(updates) >= BATCH_SIZE:
            Conversation.objects.bulk_update(updates, ['company_id'])
            updates = []
    if updates:
        Conversation.objects.bulk_update(updates, ['company_id'])

    # --- Message: lấy theo session_id của Conversation ---
    session_to_company = dict(
        Conversation.objects.exclude(company__isnull=True).values_list('session_id', 'company_id')
    )
    updates = []
    for message in Message.objects.filter(company__isnull=True).iterator(chunk_size=BATCH_SIZE):
        company_id = session_to_company.get(message.session_id, fallback_id)
        if company_id is None:
            continue
        message.company_id = company_id
        updates.append(message)
        if len(updates) >= BATCH_SIZE:
            Message.objects.bulk_update(updates, ['company_id'])
            updates = []
    if updates:
        Message.objects.bulk_update(updates, ['company_id'])

    # --- Customer: lấy theo Conversation liên kết ---
    conversation_to_company = dict(
        Conversation.objects.exclude(company__isnull=True).values_list('id', 'company_id')
    )
    updates = []
    for customer in Customer.objects.filter(company__isnull=True).iterator(chunk_size=BATCH_SIZE):
        company_id = conversation_to_company.get(customer.conversation_id, fallback_id)
        if company_id is None:
            continue
        customer.company_id = company_id
        updates.append(customer)
        if len(updates) >= BATCH_SIZE:
            Customer.objects.bulk_update(updates, ['company_id'])
            updates = []
    if updates:
        Customer.objects.bulk_update(updates, ['company_id'])

    # --- BotConfig / BotDocument: trước đây dùng chung nên gán về fallback ---
    if fallback_id is not None:
        BotConfig.objects.filter(company__isnull=True).update(company_id=fallback_id)
        BotDocument.objects.filter(company__isnull=True).update(company_id=fallback_id)


def noop_reverse(apps, schema_editor):
    """Không xoá company khi rollback — 0035 sẽ drop cả cột."""


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0035_company_scoping'),
    ]

    operations = [
        migrations.RunPython(backfill, noop_reverse),
    ]
