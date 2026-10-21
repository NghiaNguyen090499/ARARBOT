"""
Bài hướng dẫn công khai ở /huong-dan/, đọc từ bảng ``core.Article``.

Các file ``core/articles/*.json`` giờ chỉ là dữ liệu khởi tạo: migration 0057
nạp chúng vào bảng. Bài mới soạn và duyệt ở trang /bai-viet/ trong console.

Lịch sử: bài từng là file JSON đi kèm mã nguồn, review trong pull request; cái
giá là thêm bài nào cũng phải deploy. Khi người không phải lập trình viên cần tự
đăng bài thì chuyển sang model — đúng điều kiện ghi lại lúc đó.

Khối nội dung được render bằng template nên mọi thứ đều được escape — không có
đường nào để nội dung bài chèn thẻ script.
"""
import json
import os

from django.utils.text import slugify

ARTICLES_DIR = os.path.join(os.path.dirname(__file__), 'articles')

# Kiểu khối được phép. File nào khai kiểu lạ thì khối đó bị bỏ qua, không làm
# hỏng cả trang.
BLOCK_TYPES = {'h2', 'h3', 'p', 'list', 'steps', 'template', 'callout', 'faq', 'image'}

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


def _with_image_urls(blocks):
    """Khối ảnh: chỉ giữ ảnh do core/article_images.py tạo, gắn URL đầy đủ để template dùng."""
    from django.conf import settings

    from .article_images import is_valid_path

    kept = []
    for block in blocks:
        if block['type'] == 'image':
            if not is_valid_path(block.get('path')):
                continue
            block = dict(block, src=f"{settings.MEDIA_URL}{block['path']}")
        kept.append(block)
    return kept


def _cta_index(blocks):
    """Vị trí chèn lời mời liên hệ giữa bài: ngay trước đề mục H2 thứ 3 (tức hết phần H2 thứ 2).

    Bài ít đề mục thì chèn ở giữa bài; bài quá ngắn thì không chèn (đã có form cuối bài).
    """
    h2 = [i for i, block in enumerate(blocks) if block['type'] == 'h2']
    if len(h2) >= 3:
        return h2[2]
    if len(blocks) >= 6:
        return len(blocks) // 2
    return None


def _cover(data):
    from django.conf import settings

    from .article_images import dimensions, is_valid_path

    path = str(data.get('cover_image') or '')
    if not is_valid_path(path):
        return None
    width, height = dimensions(path)
    return {
        'path': path,
        'src': f'{settings.MEDIA_URL}{path}',
        'alt': str(data.get('cover_alt') or data.get('title') or '').strip(),
        'width': width,
        'height': height,
    }


def build_article(data, source_path=''):
    """Chuẩn hoá một bài (dict từ file JSON hoặc từ bảng Article) về dạng template dùng."""
    title = str(data.get('title', '')).strip()
    if not title:
        return None

    article = {
        'slug': str(data.get('slug') or vi_slug(title)),
        'title': title,
        'description': str(data.get('description', '')).strip(),
        'lead': str(data.get('lead', '')).strip(),
        'keyword': str(data.get('keyword', '')).strip(),
        'published': str(data.get('published', '') or '').strip(),
        'updated': str(data.get('updated', '') or '').strip() or str(data.get('published', '') or '').strip(),
        'related_industries': [str(s) for s in (data.get('related_industries') or [])],
        'blocks': _with_image_urls(_clean_blocks(data.get('blocks'))),
        'cover': _cover(data),
        'source_path': source_path,
    }
    article['word_count'] = _word_count(article)
    article['cta_index'] = _cta_index(article['blocks'])
    article['faqs'] = [
        item
        for block in article['blocks'] if block['type'] == 'faq'
        for item in (block.get('items') or [])
        if isinstance(item, dict) and item.get('q') and item.get('a')
    ]
    return article


def _load_file(path):
    """Đọc một file seed trong core/articles/ — chỉ migration nạp dữ liệu dùng."""
    with open(path, encoding='utf-8') as handle:
        return build_article(json.load(handle), source_path=path)


def seed_files():
    """Các bài seed trong core/articles/*.json (dict đã chuẩn hoá)."""
    if not os.path.isdir(ARTICLES_DIR):
        return []
    loaded = []
    for name in sorted(os.listdir(ARTICLES_DIR)):
        if name.endswith('.json'):
            article = _load_file(os.path.join(ARTICLES_DIR, name))
            if article:
                loaded.append(article)
    return loaded


def from_model(obj):
    """Article (model) -> dict cùng dạng với bài từ file."""
    article = build_article({
        'slug': obj.slug,
        'title': obj.title,
        'description': obj.description,
        'lead': obj.lead,
        'keyword': obj.keyword,
        'published': obj.published_on.isoformat() if obj.published_on else '',
        'updated': obj.updated_on.isoformat() if obj.updated_on else '',
        'related_industries': obj.related_industries,
        'blocks': obj.blocks,
        'cover_image': obj.cover_image,
        'cover_alt': obj.cover_alt,
    })
    if article:
        article['pk'] = obj.pk
        article['updated_at'] = obj.updated_at
    return article


def articles():
    """Mọi bài ĐÃ XUẤT BẢN, mới nhất trước."""
    from .models import Article

    loaded = [from_model(obj) for obj in Article.objects.filter(status='published')]
    loaded = [a for a in loaded if a]
    # Mới nhất lên đầu; bài chưa ghi ngày xếp cuối.
    loaded.sort(key=lambda a: a['published'], reverse=True)
    return loaded


def get_article(slug):
    """Một bài đã xuất bản theo slug, hoặc None."""
    from .models import Article

    target = str(slug or '').strip('/')
    obj = Article.objects.filter(slug=target, status='published').first()
    return from_model(obj) if obj else None


def related_articles(current_slug, limit=3):
    return [a for a in articles() if a['slug'] != current_slug][:limit]


def cover_meta(request, article):
    """Ảnh bìa của bài thành og:image — thứ Facebook/Zalo hiện khi chia sẻ link."""
    cover = article.get('cover')
    if not cover:
        return {}
    return {
        'page_image': request.build_absolute_uri(cover['src']),
        'page_image_width': cover['width'],
        'page_image_height': cover['height'],
        'page_image_alt': cover['alt'],
    }


def industry_links(article):
    """Ghép ``related_industries`` với trang lĩnh vực thật, bỏ slug không tồn tại."""
    from core.industry_pages import landing_pages

    by_slug = {page['url_slug']: page for page in landing_pages()}
    return [by_slug[slug] for slug in article.get('related_industries', []) if slug in by_slug]
