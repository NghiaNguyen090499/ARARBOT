"""Nạp các bài hướng dẫn đang có từ core/articles/*.json vào bảng Article.

Giữ nguyên slug, nên URL /huong-dan/<slug>/ đã được Google lập chỉ mục không đổi.
Bài đã có trong bảng (cùng slug) thì bỏ qua — chạy lại không ghi đè chỉnh sửa
đã làm trong console.
"""
import datetime
import json
import os

from django.db import migrations

ARTICLES_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'articles')


def _date(value):
    try:
        return datetime.date.fromisoformat(str(value or '').strip())
    except ValueError:
        return None


def seed(apps, schema_editor):
    Article = apps.get_model('core', 'Article')
    if not os.path.isdir(ARTICLES_DIR):
        return
    for name in sorted(os.listdir(ARTICLES_DIR)):
        if not name.endswith('.json'):
            continue
        with open(os.path.join(ARTICLES_DIR, name), encoding='utf-8') as handle:
            data = json.load(handle)
        slug = str(data.get('slug') or os.path.splitext(name)[0]).strip()
        if not slug or not data.get('title') or Article.objects.filter(slug=slug).exists():
            continue
        published = _date(data.get('published'))
        Article.objects.create(
            slug=slug,
            title=str(data['title']).strip(),
            description=str(data.get('description', '')).strip()[:300],
            lead=str(data.get('lead', '')).strip(),
            keyword=str(data.get('keyword', '')).strip()[:120],
            related_industries=list(data.get('related_industries') or []),
            blocks=list(data.get('blocks') or []),
            status='published',
            published_on=published,
            updated_on=_date(data.get('updated')) or published,
        )


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0056_article'),
    ]

    operations = [
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
