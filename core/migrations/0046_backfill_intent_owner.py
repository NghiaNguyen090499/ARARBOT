"""
Backfill khoá sở hữu mới cho tầng bot/intent.

Trước đây tenant là ``Company``; từ đây tầng bot/intent khoá theo ``owner`` —
tài khoản người dùng, với email làm danh tính đăng nhập. Cột ``company`` được
giữ nguyên (nullable) để migration này đảo ngược được và để phần còn lại của hệ
thống chưa chuyển đổi vẫn chạy.

Ánh xạ company → owner lấy từ ``UserRole`` đang hoạt động, ưu tiên admin rồi
manager. Company không có role nào hoạt động thì bỏ qua và để ``owner`` NULL —
không đoán bừa chủ sở hữu.
"""
from pathlib import Path

from django.db import migrations

# Thứ tự ưu tiên khi một company có nhiều người: ai cao quyền nhất là chủ.
ROLE_PRIORITY = {'admin': 0, 'manager': 1, 'agent': 2, 'viewer': 3}

PACK_DIR = Path(__file__).resolve().parent.parent / 'industry_packs'


def _pack_slugs():
    try:
        return {path.stem for path in PACK_DIR.glob('*.json')}
    except OSError:
        return set()


def _owner_by_company(apps):
    """{company_id: user_id} từ UserRole đang hoạt động."""
    UserRole = apps.get_model('core', 'UserRole')
    chosen = {}
    rows = UserRole.objects.filter(is_active=True).values('company_id', 'user_id', 'role')
    for row in rows:
        company_id = row['company_id']
        rank = ROLE_PRIORITY.get(row['role'], 99)
        current = chosen.get(company_id)
        if current is None or rank < current[1]:
            chosen[company_id] = (row['user_id'], rank)
    return {company_id: user_id for company_id, (user_id, _) in chosen.items()}


def forwards(apps, schema_editor):
    owner_of = _owner_by_company(apps)
    slugs = _pack_slugs()

    CompanyIntent = apps.get_model('core', 'CompanyIntent')
    IntentVersion = apps.get_model('core', 'IntentVersion')
    BotConfig = apps.get_model('core', 'BotConfig')
    FacebookPage = apps.get_model('core', 'FacebookPage')

    # Page mang lĩnh vực của công ty sở hữu nó làm giá trị khởi điểm; từ đây
    # mỗi Page tự chỉnh lĩnh vực riêng được.
    for page in FacebookPage.objects.select_related('company').all():
        changes = []
        if page.company_id and not page.industry:
            industry = getattr(page.company, 'industry', '') or ''
            if industry:
                page.industry = industry
                changes.append('industry')
        if changes:
            page.save(update_fields=changes)

    for intent in CompanyIntent.objects.all():
        changes = []
        owner_id = owner_of.get(intent.company_id)
        if owner_id and not intent.owner_id:
            intent.owner_id = owner_id
            changes.append('owner')
        # Intent có domain khớp một bộ lĩnh vực thì coi là do pack sinh ra, nên
        # sau này đổi lĩnh vực được phép dọn tự động. Còn lại là người tự viết.
        intent.source = 'pack' if intent.domain in slugs else 'manual'
        changes.append('source')
        intent.save(update_fields=changes)

    for version in IntentVersion.objects.all():
        owner_id = owner_of.get(version.company_id)
        if owner_id and not version.owner_id:
            version.owner_id = owner_id
            version.save(update_fields=['owner'])

    for config in BotConfig.objects.all():
        owner_id = owner_of.get(config.company_id)
        if owner_id and not config.owner_id:
            config.owner_id = owner_id
            config.save(update_fields=['owner'])


def backwards(apps, schema_editor):
    """Xoá khoá mới; cột company chưa bị đụng nên dữ liệu cũ còn nguyên."""
    for model_name in ('CompanyIntent', 'IntentVersion', 'BotConfig'):
        apps.get_model('core', model_name).objects.update(owner=None, facebook_page=None)
    apps.get_model('core', 'FacebookPage').objects.update(industry='')


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0045_intent_owner_scope'),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
