"""
Bài hướng dẫn công khai, sinh từ ``core/articles/*.json``.

Vì sao lại là file JSON chứ không phải model + admin: cùng lý do với
``industry_packs`` — nội dung đi kèm mã nguồn, review được trong pull request,
không cần migration, và không mở thêm một bề mặt soạn thảo có thể nhúng HTML.
Đổi lại, thêm bài là phải deploy. Khi nào cần người không phải lập trình viên tự
đăng bài thì mới chuyển sang model.

Khối nội dung được render bằng template nên mọi thứ đều được escape — không có
đường nào để một file bài viết chèn thẻ script.
"""
import json
import os
from functools import lru_cache

from django.utils.text import slugify

ARTICLES_DIR = os.path.join(os.path.dirname(__file__), 'articles')

# Kiểu khối được phép. File nào khai kiểu lạ thì khối đó bị bỏ qua, không làm
# hỏng cả trang.
BLOCK_TYPES = {'h2', 'h3', 'p', 'list', 'steps', 'template', 'callout', 'faq'}

_VI_EXTRA = str.maketrans({'đ': 'd', 'Đ': 'D'})


def vi_slug(text):
    return slugify(str(text or '').translate(_VI_EXTRA))


def _clean_blocks(raw_blocks):
    blocks = []
    for block in raw_blocks or []:
        if not isinstance(block, dict):
            continue
        kind = str(block.get('type', '')).strip()
        if kind not in BLOCK_TYPES:
            continue
        block = dict(block)
        block['type'] = kind
        blocks.append(block)
    return blocks


def _word_count(article):
    """Đếm chữ để biết bài có mỏng không — dùng trong test, không hiển thị."""
    parts = [article.get('lead', ''), article.get('title', '')]
    for block in article['blocks']:
        parts.append(block.get('text', ''))
        parts.append(block.get('note', ''))
        parts.extend(block.get('items', []) if isinstance(block.get('items'), list) and
                     all(isinstance(i, str) for i in block.get('items', [])) else [])
        for item in block.get('items', []) or []:
            if isinstance(item, dict):
                parts.extend([item.get('q', ''), item.get('a', ''), item.get('text', '')])
    return len(' '.join(str(p) for p in parts).split())


def _load_file(path):
    with open(path, encoding='utf-8') as handle:
        data = json.load(handle)

    title = str(data.get('title', '')).strip()
    if not title:
        return None

    article = {
        'slug': str(data.get('slug') or vi_slug(title)),
        'title': title,
        'description': str(data.get('description', '')).strip(),
        'lead': str(data.get('lead', '')).strip(),
        'keyword': str(data.get('keyword', '')).strip(),
        'published': str(data.get('published', '')).strip(),
        'updated': str(data.get('updated', '')).strip() or str(data.get('published', '')).strip(),
        'related_industries': [str(s) for s in (data.get('related_industries') or [])],
        'blocks': _clean_blocks(data.get('blocks')),
        'source_path': path,
    }
    article['word_count'] = _word_count(article)
    article['faqs'] = [
        item
        for block in article['blocks'] if block['type'] == 'faq'
        for item in (block.get('items') or [])
        if isinstance(item, dict) and item.get('q') and item.get('a')
    ]
    return article


@lru_cache(maxsize=1)
def _load_all():
    if not os.path.isdir(ARTICLES_DIR):
        return ()
    articles = []
    for name in sorted(os.listdir(ARTICLES_DIR)):
        if not name.endswith('.json'):
            continue
        article = _load_file(os.path.join(ARTICLES_DIR, name))
        if article:
            articles.append(article)
    # Mới nhất lên đầu; bài chưa ghi ngày xếp cuối.
    articles.sort(key=lambda a: a['published'], reverse=True)
    return tuple(articles)


def articles():
    """Mọi bài hướng dẫn, mới nhất trước."""
    return list(_load_all())


def get_article(slug):
    target = str(slug or '').strip('/')
    for article in _load_all():
        if article['slug'] == target:
            return article
    return None


def related_articles(current_slug, limit=3):
    return [a for a in _load_all() if a['slug'] != current_slug][:limit]


def industry_links(article):
    """Ghép ``related_industries`` với trang lĩnh vực thật, bỏ slug không tồn tại."""
    from core.industry_pages import landing_pages

    by_slug = {page['url_slug']: page for page in landing_pages()}
    return [by_slug[slug] for slug in article.get('related_industries', []) if slug in by_slug]
