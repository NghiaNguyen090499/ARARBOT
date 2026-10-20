"""
Ảnh minh hoạ cho bài hướng dẫn: nhận file tải lên, mã hoá lại, lưu dưới /media/articles/.

Không bao giờ lưu nguyên file người dùng gửi. Mọi ảnh được Pillow mở, kiểm tra,
thu nhỏ rồi ghi lại thành WebP — cách này đồng thời:

* loại file giả dạng ảnh (polyglot, HTML đổi đuôi .jpg…): Pillow không mở được là từ chối;
* xoá EXIF, kể cả toạ độ GPS trong ảnh chụp điện thoại;
* giữ trang nhẹ: tối đa 1600px chiều ngang, WebP chất lượng 82.

Tên file là chuỗi ngẫu nhiên, không lấy từ tên gốc.
"""
import io
import os
import re
import uuid

from django.conf import settings
from django.utils import timezone

MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_WIDTH = 1600
WEBP_QUALITY = 82
ALLOWED_FORMATS = {'JPEG', 'PNG', 'WEBP', 'GIF'}
# Chặn "bom giải nén": ảnh khai kích thước khổng lồ để làm sập máy khi mở.
MAX_PIXELS = 40_000_000
SUBDIR = 'articles'
# Chỉ chấp nhận đường dẫn do chính module này sinh ra trong khối ảnh của bài.
PATH_RE = re.compile(r'^articles/\d{4}/\d{2}/[0-9a-f]{32}\.webp$')


class ImageError(Exception):
    """Lỗi người dùng đọc được — hiện thẳng trên trình soạn."""


def is_valid_path(path):
    return bool(PATH_RE.match(str(path or '')))


def path_from_url(url):
    """'/media/articles/2026/10/<hex>.webp' -> 'articles/2026/10/<hex>.webp' nếu hợp lệ, ngược lại ''."""
    url = str(url or '')
    prefix = settings.MEDIA_URL
    path = url[len(prefix):] if url.startswith(prefix) else url
    return path if is_valid_path(path) else ''


def save_upload(upload, user=None):
    """Nhận UploadedFile, trả về ArticleImage đã lưu. Ném ImageError nếu file không dùng được."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    from .models import ArticleImage

    if upload.size > MAX_UPLOAD_BYTES:
        raise ImageError(f'Ảnh nặng quá {MAX_UPLOAD_BYTES // (1024 * 1024)}MB.')

    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    raw = upload.read()
    try:
        probe = Image.open(io.BytesIO(raw))
        probe.verify()                      # phát hiện file hỏng / giả
        image = Image.open(io.BytesIO(raw))  # verify() làm hỏng đối tượng, mở lại
        if image.format not in ALLOWED_FORMATS:
            raise ImageError('Chỉ nhận ảnh JPG, PNG, WebP hoặc GIF.')
        image.load()
    except ImageError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError):
        raise ImageError('File không phải ảnh hợp lệ hoặc quá lớn.')

    # Ảnh chụp điện thoại hay xoay bằng EXIF: xoay thật rồi mới bỏ EXIF.
    image = ImageOps.exif_transpose(image)
    if getattr(image, 'is_animated', False):
        image.seek(0)
    has_alpha = image.mode in ('RGBA', 'LA') or (image.mode == 'P' and 'transparency' in image.info)
    image = image.convert('RGBA' if has_alpha else 'RGB')
    if image.width > MAX_WIDTH:
        image = image.resize((MAX_WIDTH, round(image.height * MAX_WIDTH / image.width)), Image.LANCZOS)

    now = timezone.now()
    rel = f'{SUBDIR}/{now:%Y}/{now:%m}/{uuid.uuid4().hex}.webp'
    absolute = os.path.join(settings.MEDIA_ROOT, rel)
    os.makedirs(os.path.dirname(absolute), exist_ok=True)
    image.save(absolute, 'WEBP', quality=WEBP_QUALITY, method=6)

    return ArticleImage.objects.create(
        path=rel,
        width=image.width,
        height=image.height,
        bytes=os.path.getsize(absolute),
        original_name=os.path.basename(str(upload.name or ''))[:200],
        uploaded_by=user if getattr(user, 'is_authenticated', False) else None,
    )


def dimensions(path):
    """(width, height) của ảnh đã lưu, hoặc (None, None)."""
    from .models import ArticleImage

    row = ArticleImage.objects.filter(path=path).values_list('width', 'height').first()
    return row or (None, None)
