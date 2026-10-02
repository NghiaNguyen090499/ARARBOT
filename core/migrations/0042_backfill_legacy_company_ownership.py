"""
Hoàn tất company scoping cho dữ liệu legacy khi hệ thống đã có nhiều công ty.

Migration 0036 chỉ có thể dùng fallback khi DB có đúng một công ty hoặc slug
``mobilecity``. Một số installation đã đổi tên công ty legacy trước khi thêm
tenant thứ hai, nên các bản ghi cũ vẫn còn ``company_id = NULL``.

Các tín hiệu được dùng, theo thứ tự an toàn:
1. Company duy nhất của user sở hữu kết nối.
2. Page/OA id xuất hiện trong raw webhook của hội thoại.
3. Company duy nhất đã tồn tại tại thời điểm bản ghi được tạo.

Nếu không suy ra duy nhất thì giữ NULL (fail closed), không đoán.
"""

from collections import defaultdict

from django.db import migrations


BATCH_SIZE = 1000


def _company_at_time(Company, created_at):
    if not created_at:
        return None
    company_ids = list(
        Company.objects.filter(created_at__lte=created_at)
        .order_by("created_at")
        .values_list("id", flat=True)[:2]
    )
    return company_ids[0] if len(company_ids) == 1 else None


def _sole_user_company(UserRole, user_id):
    if not user_id:
        return None
    company_ids = list(
        UserRole.objects.filter(user_id=user_id, is_active=True)
        .values_list("company_id", flat=True)
        .distinct()[:2]
    )
    return company_ids[0] if len(company_ids) == 1 else None


def _matching_ids(value, known_ids):
    """Tìm platform id theo giá trị chính xác trong JSON, không substring."""
    matches = set()
    if isinstance(value, dict):
        for nested in value.values():
            matches.update(_matching_ids(nested, known_ids))
    elif isinstance(value, (list, tuple)):
        for nested in value:
            matches.update(_matching_ids(nested, known_ids))
    elif value is not None:
        candidate = str(value)
        if candidate in known_ids:
            matches.add(candidate)
    return matches


def _bulk_company_update(model, objects):
    for start in range(0, len(objects), BATCH_SIZE):
        model.objects.bulk_update(objects[start:start + BATCH_SIZE], ["company"])


def backfill(apps, schema_editor):
    Company = apps.get_model("core", "Company")
    UserRole = apps.get_model("core", "UserRole")
    FacebookPage = apps.get_model("core", "FacebookPage")
    ZaloOfficialAccount = apps.get_model("core", "ZaloOfficialAccount")
    Conversation = apps.get_model("core", "Conversation")
    Message = apps.get_model("core", "Message")
    Customer = apps.get_model("core", "Customer")
    BotConfig = apps.get_model("core", "BotConfig")
    BotDocument = apps.get_model("core", "BotDocument")
    FlowiseLog = apps.get_model("core", "FlowiseLog")
    FlowiseIntentRecord = apps.get_model("core", "FlowiseIntentRecord")

    # Kết nối có user owner và user chỉ thuộc một company là tín hiệu mạnh nhất.
    for model in (FacebookPage, ZaloOfficialAccount):
        updates = []
        for connection in model.objects.filter(company__isnull=True):
            company_id = _sole_user_company(UserRole, connection.user_id)
            if company_id:
                connection.company_id = company_id
                updates.append(connection)
        _bulk_company_update(model, updates)

    facebook_ids = {
        str(value)
        for value in FacebookPage.objects.values_list("page_id", flat=True)
        if value
    }
    zalo_ids = {
        str(value)
        for value in ZaloOfficialAccount.objects.values_list("oa_id", flat=True)
        if value
    }
    known_connection_ids = facebook_ids | zalo_ids

    # Quét raw webhook một lần để ánh xạ session -> platform connection ids.
    session_connections = defaultdict(set)
    if known_connection_ids:
        null_sessions = set(
            Conversation.objects.filter(company__isnull=True)
            .values_list("session_id", flat=True)
        )
        for session_id, raw in Message.objects.filter(
            session_id__in=null_sessions
        ).values_list("session_id", "raw"):
            session_connections[session_id].update(
                _matching_ids(raw, known_connection_ids)
            )

    conversation_created_at = dict(
        Conversation.objects.filter(company__isnull=True)
        .values_list("session_id", "created_at")
    )

    # Kết nối import cũ đôi khi mất owner. Nếu mọi hội thoại lịch sử khớp với
    # kết nối đều chỉ về một company theo timeline, có thể phục hồi owner.
    for model, id_field in (
        (FacebookPage, "page_id"),
        (ZaloOfficialAccount, "oa_id"),
    ):
        updates = []
        for connection in model.objects.filter(company__isnull=True):
            connection_id = str(getattr(connection, id_field) or "")
            inferred = {
                _company_at_time(Company, created_at)
                for session_id, created_at in conversation_created_at.items()
                if connection_id in session_connections.get(session_id, set())
            }
            inferred.discard(None)
            if len(inferred) == 1:
                connection.company_id = inferred.pop()
                updates.append(connection)
        _bulk_company_update(model, updates)

    connection_company = {
        str(platform_id): company_id
        for platform_id, company_id in list(
            FacebookPage.objects.exclude(company__isnull=True)
            .values_list("page_id", "company_id")
        ) + list(
            ZaloOfficialAccount.objects.exclude(company__isnull=True)
            .values_list("oa_id", "company_id")
        )
        if platform_id
    }

    conversation_updates = []
    for conversation in Conversation.objects.filter(company__isnull=True):
        connection_ids = set(session_connections.get(conversation.session_id, set()))
        connection_ids.update(
            _matching_ids(conversation.metadata, set(connection_company))
        )
        candidates = {
            connection_company[connection_id]
            for connection_id in connection_ids
            if connection_id in connection_company
        }
        company_id = candidates.pop() if len(candidates) == 1 else None
        if company_id is None:
            company_id = _company_at_time(Company, conversation.created_at)
        if company_id:
            conversation.company_id = company_id
            conversation_updates.append(conversation)
    _bulk_company_update(Conversation, conversation_updates)

    session_company = dict(
        Conversation.objects.exclude(company__isnull=True)
        .values_list("session_id", "company_id")
    )

    message_updates = []
    for message in Message.objects.filter(company__isnull=True):
        company_id = session_company.get(message.session_id)
        if company_id:
            message.company_id = company_id
            message_updates.append(message)
    _bulk_company_update(Message, message_updates)

    customer_updates = []
    for customer in Customer.objects.filter(
        company__isnull=True,
        conversation__company__isnull=False,
    ).select_related("conversation"):
        customer.company_id = customer.conversation.company_id
        customer_updates.append(customer)
    _bulk_company_update(Customer, customer_updates)

    # Bot config/doc legacy thường được tạo khi installation mới có một tenant.
    config_updates = []
    for config in BotConfig.objects.filter(company__isnull=True):
        company_id = _company_at_time(Company, config.created_at)
        if company_id:
            config.company_id = company_id
            config_updates.append(config)
    _bulk_company_update(BotConfig, config_updates)

    document_updates = []
    for document in BotDocument.objects.filter(company__isnull=True):
        company_id = None
        if document.bot_config_id:
            company_id = (
                BotConfig.objects.filter(pk=document.bot_config_id)
                .values_list("company_id", flat=True)
                .first()
            )
        if company_id is None:
            company_id = _company_at_time(Company, document.created_at)
        if company_id:
            document.company_id = company_id
            document_updates.append(document)
    _bulk_company_update(BotDocument, document_updates)

    for model in (FlowiseLog, FlowiseIntentRecord):
        updates = []
        for record in model.objects.filter(company__isnull=True):
            company_id = session_company.get(record.session_id)
            if company_id:
                record.company_id = company_id
                updates.append(record)
        _bulk_company_update(model, updates)


def noop_reverse(apps, schema_editor):
    """Không xoá owner đã phục hồi khi rollback."""


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0041_alter_botdocument_type"),
    ]

    operations = [
        migrations.RunPython(backfill, noop_reverse),
    ]
