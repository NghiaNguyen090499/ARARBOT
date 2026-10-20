"""
Bảng kiểm SEO cho bài hướng dẫn — một nguồn quy tắc duy nhất.

Trang soạn bài gọi ``check()`` qua API để hiện điểm khi đang gõ; nút "Xuất bản"
gọi lại đúng hàm này và từ chối nếu còn mục ``blocking``. Ngưỡng lấy theo những
gì Google hiển thị thật: title bị cắt quanh 60-65 ký tự, description quanh
155-160 ký tự.
"""
import re

from .article_pages import _clean_blocks, _word_count

TITLE_MIN, TITLE_MAX, TITLE_HARD_MAX = 30, 65, 70
DESC_MIN, DESC_MAX = 120, 160
MIN_WORDS = 900          # khớp core/test_articles.py
MIN_H2 = 3
SLUG_RE = re.compile(r'^[a-z0-9]+(?:-[a-z0-9]+)*$')


def _norm(text):
    return ' '.join(str(text or '').lower().split())


def _first_paragraph(blocks):
    for block in blocks:
        if block['type'] == 'p' and block.get('text'):
            return block['text']
    return ''


def check(data, exclude_pk=None):
    """Chấm một bài (dict các trường của Article). Trả về dict cho cả API lẫn template.

    ``exclude_pk``: bài đang sửa, để không tự báo trùng slug/tiêu đề với chính nó.
    """
    from .industry_pages import landing_pages
    from .models import Article

    title = str(data.get('title') or '').strip()
    description = str(data.get('description') or '').strip()
    lead = str(data.get('lead') or '').strip()
    keyword = _norm(data.get('keyword'))
    slug = str(data.get('slug') or '').strip()
    blocks = _clean_blocks(data.get('blocks'))
    industries = [str(s) for s in (data.get('related_industries') or [])]
    words = _word_count({'title': title, 'lead': lead, 'blocks': blocks})

    others = Article.objects.exclude(pk=exclude_pk) if exclude_pk else Article.objects.all()
    items = []

    def add(key, ok, label, detail, blocking=False, warn_only=False):
        status = 'ok' if ok else ('warn' if warn_only else 'fail')
        items.append({
            'key': key, 'status': status, 'label': label, 'detail': detail,
            'blocking': bool(blocking and not ok),
        })

    # --- Tiêu đề
    n = len(title)
    if not title:
        add('title', False, 'Tiêu đề', 'Chưa có tiêu đề.', blocking=True)
    elif n > TITLE_HARD_MAX:
        add('title', False, 'Tiêu đề', f'{n} ký tự — Google sẽ cắt. Rút xuống dưới {TITLE_MAX}.', blocking=True)
    else:
        add('title', TITLE_MIN <= n <= TITLE_MAX, 'Tiêu đề',
            f'{n} ký tự (nên {TITLE_MIN}–{TITLE_MAX}).', warn_only=True)

    # --- Mô tả
    n = len(description)
    if not description:
        add('description', False, 'Meta description', 'Chưa có mô tả — Google sẽ tự cắt một đoạn bất kỳ.', blocking=True)
    else:
        add('description', DESC_MIN <= n <= DESC_MAX, 'Meta description',
            f'{n} ký tự (nên {DESC_MIN}–{DESC_MAX}).', warn_only=True)

    # --- Slug
    if not slug or not SLUG_RE.match(slug):
        add('slug', False, 'Đường dẫn (slug)', 'Chỉ dùng chữ thường không dấu, số và dấu gạch ngang.', blocking=True)
    elif others.filter(slug=slug).exists():
        add('slug', False, 'Đường dẫn (slug)', f'"{slug}" đã có bài khác dùng.', blocking=True)
    else:
        add('slug', True, 'Đường dẫn (slug)', f'/huong-dan/{slug}/')

    # --- Từ khoá
    if not keyword:
        add('keyword', False, 'Từ khoá chính', 'Chưa đặt từ khoá — không chấm được các mục bên dưới.', warn_only=True)
    else:
        add('keyword', True, 'Từ khoá chính', f'“{keyword}”')
        add('kw_title', keyword in _norm(title), 'Từ khoá trong tiêu đề',
            'Có.' if keyword in _norm(title) else 'Tiêu đề chưa chứa nguyên cụm từ khoá.', warn_only=True)
        add('kw_desc', keyword in _norm(description), 'Từ khoá trong mô tả',
            'Có.' if keyword in _norm(description) else 'Mô tả chưa chứa từ khoá.', warn_only=True)
        opening = _norm(lead or _first_paragraph(blocks))
        add('kw_lead', keyword in opening, 'Từ khoá ở đoạn mở đầu',
            'Có.' if keyword in opening else 'Đoạn mở đầu chưa nhắc từ khoá.', warn_only=True)

    # --- Nội dung
    add('lead', bool(lead), 'Đoạn mở đầu', 'Có.' if lead else 'Thêm 1–3 câu tóm ý bài dưới tiêu đề.', warn_only=True)
    add('words', words >= MIN_WORDS, 'Độ dài bài',
        f'{words} chữ (tối thiểu {MIN_WORDS} để không bị coi là nội dung mỏng).', blocking=True)
    h2 = sum(1 for b in blocks if b['type'] == 'h2' and b.get('text'))
    add('h2', h2 >= MIN_H2, 'Đề mục H2', f'{h2} đề mục (nên ≥ {MIN_H2}) — giúp Google hiểu cấu trúc.', warn_only=True)
    faqs = sum(
        1 for b in blocks if b['type'] == 'faq'
        for item in (b.get('items') or []) if isinstance(item, dict) and item.get('q') and item.get('a')
    )
    add('faq', faqs >= 2, 'Câu hỏi thường gặp',
        f'{faqs} câu (nên ≥ 2) — được đánh dấu FAQPage cho kết quả tìm kiếm.', warn_only=True)

    # --- Ảnh
    images = [b for b in blocks if b['type'] == 'image']
    no_alt = sum(1 for b in images if not str(b.get('alt') or '').strip())
    if images:
        add('img_alt', not no_alt, 'Mô tả ảnh (alt)',
            f'{no_alt}/{len(images)} ảnh chưa có alt — Google và trình đọc màn hình không hiểu ảnh.'
            if no_alt else f'{len(images)} ảnh đều có alt.', blocking=True)
    else:
        add('img_alt', False, 'Ảnh minh hoạ', 'Chưa có ảnh nào — bài có ảnh dễ được đọc hết và lên Google Ảnh.', warn_only=True)
    cover = str(data.get('cover_image') or '').strip()
    add('cover', bool(cover), 'Ảnh bìa',
        'Có — dùng làm ảnh xem trước khi chia sẻ Facebook/Zalo.' if cover
        else 'Chưa có — chia sẻ link sẽ dùng ảnh chung của website.', warn_only=True)

    # --- Liên kết nội bộ
    valid = {page['url_slug'] for page in landing_pages()}
    linked = [s for s in industries if s in valid]
    add('internal', bool(linked), 'Liên kết tới trang ngành',
        f'{len(linked)} trang ngành.' if linked else 'Chọn ít nhất 1 ngành liên quan để có liên kết nội bộ.', warn_only=True)

    # --- Trùng lặp
    dup = title and others.filter(title__iexact=title).exists()
    add('dup_title', not dup, 'Tiêu đề không trùng bài khác', 'Trùng tiêu đề một bài đã có.' if dup else 'Không trùng.', warn_only=True)

    total = len(items)
    passed = sum(1 for item in items if item['status'] == 'ok')
    return {
        'score': round(passed / total * 100) if total else 0,
        'passed': passed,
        'total': total,
        'words': words,
        'blocking': [item for item in items if item['blocking']],
        'can_publish': not any(item['blocking'] for item in items),
        'items': items,
    }
