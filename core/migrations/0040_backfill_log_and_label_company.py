"""
Gán công ty cho dữ liệu đã có trước khi bật scoping cho log và nhãn.

- ``FlowiseLog`` / ``FlowiseIntentRecord``: suy từ hội thoại cùng ``session_id``.
  Bản ghi không tìm được hội thoại (session đã bị xoá) thì để ``NULL`` — sau khi
  bật scoping chúng biến mất khỏi UI của mọi công ty, đúng theo nguyên tắc
  fail-closed: thà mất hiển thị còn hơn lộ chéo tenant.
- ``Label``: bộ nhãn cũ là dùng chung nên **nhân bản cho từng công ty** thay vì
  gán hết cho công ty mặc định — nếu không, các công ty khác mất sạch nhãn phân
  loại đang chạy.
"""
from django.db import migrations


def backfill(apps, schema_editor):
    Conversation = apps.get_model('core', 'Conversation')
    FlowiseLog = apps.get_model('core', 'FlowiseLog')
    FlowiseIntentRecord = apps.get_model('core', 'FlowiseIntentRecord')
    Label = apps.get_model('core', 'Label')
    Company = apps.get_model('core', 'Company')

    session_company = dict(
        Conversation.objects.exclude(company__isnull=True)
        .values_list('session_id', 'company_id')
    )

    for model in (FlowiseLog, FlowiseIntentRecord):
        updates = []
        for pk, session_id in model.objects.filter(company__isnull=True).values_list('id', 'session_id'):
            company_id = session_company.get(session_id)
            if company_id:
                updates.append(model(id=pk, company_id=company_id))
        for start in range(0, len(updates), 500):
            model.objects.bulk_update(updates[start:start + 500], ['company'])

    # FlowiseIntentRecord còn có FK conversation trực tiếp — dùng nốt cho các
    # bản ghi mà session_id không khớp (ví dụ session bị đổi tên).
    remaining = FlowiseIntentRecord.objects.filter(
        company__isnull=True, conversation__isnull=False, conversation__company__isnull=False,
    ).values_list('id', 'conversation__company_id')
    updates = [FlowiseIntentRecord(id=pk, company_id=company_id) for pk, company_id in remaining]
    for start in range(0, len(updates), 500):
        FlowiseIntentRecord.objects.bulk_update(updates[start:start + 500], ['company'])

    companies = list(Company.objects.all().values_list('id', flat=True))
    if not companies:
        return

    shared_labels = list(Label.objects.filter(company__isnull=True))
    if not shared_labels:
        return

    first, rest = companies[0], companies[1:]
    clones = []
    for company_id in rest:
        taken = set(
            Label.objects.filter(company_id=company_id).values_list('name', flat=True)
        )
        for label in shared_labels:
            if label.name in taken:
                continue
            clones.append(Label(
                company_id=company_id,
                name=label.name,
                keywords=label.keywords,
                description=label.description,
                is_active=label.is_active,
                priority=label.priority,
            ))
    Label.objects.bulk_create(clones, batch_size=200)
    Label.objects.filter(company__isnull=True).update(company_id=first)


def unbackfill(apps, schema_editor):
    """Chỉ gỡ liên kết, không xoá dữ liệu."""
    for name in ('FlowiseLog', 'FlowiseIntentRecord', 'Label'):
        apps.get_model('core', name).objects.update(company=None)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0039_automationrule_automationrun_and_more'),
    ]

    operations = [
        migrations.RunPython(backfill, unbackfill),
    ]
