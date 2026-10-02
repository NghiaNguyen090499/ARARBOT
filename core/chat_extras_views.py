"""
API phụ trợ cho khung chat của nhân viên:

- ``/api_dashboard/canned/*``      : câu trả lời nhanh (gõ ``/tu-khoa`` trong ô chat)
- ``/api_dashboard/send-attachment/``: gửi ảnh cho khách qua Facebook/Zalo

Tách riêng khỏi ``core/views.py`` (đã hơn 4.000 dòng) để phần chat của nhân
viên có một chỗ rõ ràng.
"""
import json
import logging
import os
import re
import uuid

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, Http404, JsonResponse
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from .company_scope import request_scope, scope_queryset
from .integrations import send_attachment_by_channel
from .kpi import find_latest_open_lead_for_conversation, mark_first_human_followup
from .models import CannedResponse, Conversation, Message
from .utils import now_utc

logger = logging.getLogger(__name__)

SHORTCUT_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,39}$')

# Giới hạn tự đặt thấp hơn hạn mức nền tảng (Facebook 8MB ảnh / 25MB file) để
# tránh timeout khi Facebook/Zalo tải file từ server mình.
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
ALLOWED_IMAGE_TYPES = {
    'image/jpeg': '.jpg',
    'image/png': '.png',
    'image/gif': '.gif',
    'image/webp': '.webp',
}
UPLOAD_SUBDIR = 'agent_uploads'
UPLOAD_EXT_CONTENT_TYPES = {
    '.jpg': 'image/jpeg',
    '.png': 'image/png',
    '.gif': 'image/gif',
    '.webp': 'image/webp',
}
# Tên file do server sinh: 32 ký tự hex của uuid4 + đuôi ảnh. Regex này là lớp
# chặn path traversal cho view phục vụ file công khai bên dưới.
UPLOAD_NAME_RE = re.compile(r'^[0-9a-f]{32}\.(?:jpg|png|gif|webp)$')


# ===================== CÂU TRẢ LỜI NHANH =====================

def _canned_queryset(request):
    """Mẫu của công ty hiện tại + mẫu dùng chung (``company=None``)."""
    company, sees_all = request_scope(request)
    queryset = CannedResponse.objects.filter(is_active=True)

    if sees_all:
        return queryset
    if company is None:
        return queryset.filter(company__isnull=True)
    return queryset.filter(Q(company=company) | Q(company__isnull=True))


def _serialize_canned(item):
    return {
        'id': str(item.id),
        'shortcut': item.shortcut,
        'title': item.title,
        'content': item.content,
        'is_shared': item.company_id is None,
        'sort_order': item.sort_order,
    }


@login_required
@require_GET
def api_canned_list(request):
    """GET /api_dashboard/canned/ — danh sách câu trả lời nhanh."""
    items = _canned_queryset(request).order_by('sort_order', 'shortcut')[:200]
    return JsonResponse({
        'ok': True,
        'items': [_serialize_canned(item) for item in items],
    })


@login_required
@require_POST
def api_canned_save(request):
    """POST /api_dashboard/canned/save/ — tạo mới hoặc sửa mẫu của công ty."""
    try:
        data = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'ok': False, 'error': 'Invalid JSON'}, status=400)

    shortcut = str(data.get('shortcut') or '').strip().lower()
    title = str(data.get('title') or '').strip()
    content = str(data.get('content') or '').strip()
    item_id = str(data.get('id') or '').strip()

    if not SHORTCUT_RE.match(shortcut):
        return JsonResponse({
            'ok': False,
            'error': 'Từ khoá chỉ gồm chữ không dấu, số, "-" hoặc "_" (tối đa 40 ký tự).',
        }, status=400)
    if not content:
        return JsonResponse({'ok': False, 'error': 'Nội dung không được để trống.'}, status=400)
    if len(content) > 4000:
        return JsonResponse({'ok': False, 'error': 'Nội dung tối đa 4000 ký tự.'}, status=400)

    company, sees_all = request_scope(request)
    if company is None and not sees_all:
        return JsonResponse({
            'ok': False,
            'error': 'Tài khoản chưa thuộc công ty nào nên chưa lưu được mẫu.',
        }, status=403)

    if not title:
        title = content[:60].replace('\n', ' ')

    item = None
    if item_id:
        # Chỉ cho sửa mẫu của chính công ty mình (mẫu dùng chung do admin quản lý).
        item = scope_queryset(CannedResponse.objects.all(), request).filter(id=item_id).first()
        if item is None:
            return JsonResponse({'ok': False, 'error': 'Không tìm thấy mẫu để sửa.'}, status=404)

    duplicate = CannedResponse.objects.filter(company=company, shortcut=shortcut)
    if item is not None:
        duplicate = duplicate.exclude(id=item.id)
    if duplicate.exists():
        return JsonResponse({
            'ok': False,
            'error': f'Từ khoá "/{shortcut}" đã tồn tại. Hãy chọn từ khoá khác.',
        }, status=409)

    if item is None:
        item = CannedResponse(
            company=company,
            created_by=request.user if request.user.is_authenticated else None,
        )

    item.shortcut = shortcut
    item.title = title[:120]
    item.content = content
    item.is_active = True
    item.save()

    return JsonResponse({'ok': True, 'item': _serialize_canned(item)})


@login_required
@require_POST
def api_canned_delete(request):
    """POST /api_dashboard/canned/delete/ — xoá mẫu của công ty."""
    try:
        data = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'ok': False, 'error': 'Invalid JSON'}, status=400)

    item_id = str(data.get('id') or '').strip()
    if not item_id:
        return JsonResponse({'ok': False, 'error': 'Thiếu id.'}, status=400)

    item = scope_queryset(CannedResponse.objects.all(), request).filter(id=item_id).first()
    if item is None:
        return JsonResponse({'ok': False, 'error': 'Không tìm thấy mẫu.'}, status=404)

    item.delete()
    return JsonResponse({'ok': True})


# ===================== GỬI ẢNH =====================

def _store_upload(upload):
    """Lưu file vào MEDIA_ROOT/agent_uploads và trả về (đường dẫn tương đối, lỗi)."""
    content_type = (upload.content_type or '').split(';')[0].strip().lower()
    extension = ALLOWED_IMAGE_TYPES.get(content_type)
    if not extension:
        return None, 'Chỉ hỗ trợ ảnh JPG, PNG, GIF hoặc WEBP.'

    if upload.size and upload.size > MAX_UPLOAD_BYTES:
        limit_mb = MAX_UPLOAD_BYTES // (1024 * 1024)
        return None, f'Ảnh vượt quá {limit_mb}MB.'

    # Tên file do server sinh: không dùng tên gốc để tránh path traversal và
    # tránh lộ thông tin từ máy nhân viên.
    relative_path = os.path.join(UPLOAD_SUBDIR, f'{uuid.uuid4().hex}{extension}')
    saved_path = default_storage.save(relative_path, upload)
    return saved_path, None


@login_required
@require_POST
def api_send_attachment(request):
    """POST /api_dashboard/send-attachment/ (multipart) — gửi ảnh cho khách.

    Fields: ``session_id``, ``file``.
    """
    session_id = (request.POST.get('session_id') or '').strip()
    upload = request.FILES.get('file')

    if not session_id or upload is None:
        return JsonResponse({'ok': False, 'error': 'Thiếu session_id hoặc file.'}, status=400)
    if not re.match(r'^[a-zA-Z0-9:_-]+$', session_id):
        return JsonResponse({'ok': False, 'error': 'session_id không hợp lệ.'}, status=400)

    conversation = scope_queryset(
        Conversation.objects.all(), request
    ).filter(session_id=session_id).first()
    if conversation is None:
        # Hội thoại tạo trước khi bật company scoping chưa có company — vẫn cho
        # gửi (giống api_send), nhưng không mở cửa cho hội thoại của công ty khác.
        conversation = Conversation.objects.filter(
            session_id=session_id, company__isnull=True
        ).first()
    if conversation is None:
        return JsonResponse({'ok': False, 'error': 'Không tìm thấy hội thoại.'}, status=404)

    if conversation.mode != 'human':
        return JsonResponse({
            'ok': False,
            'error': 'Hội thoại đang ở chế độ bot. Hãy nhấn Tiếp quản trước khi gửi.',
        }, status=409)

    # Cùng luật cửa sổ 24 giờ của Facebook như khi gửi tin nhắn thường.
    from .views import _get_facebook_messaging_window_error, sync_broadcast_message_to_websocket

    window_error = _get_facebook_messaging_window_error(conversation)
    if window_error:
        return JsonResponse({
            'ok': False,
            'error': window_error['error'],
            'details': window_error,
        }, status=400)

    saved_path, error = _store_upload(upload)
    if error:
        return JsonResponse({'ok': False, 'error': error}, status=400)

    # Không dùng MEDIA_URL: nginx của môi trường này không phục vụ /media/ ra
    # internet, mà Facebook/Zalo phải tải được ảnh. Dùng route riêng bên dưới.
    media_url = request.build_absolute_uri(
        reverse('agent_upload_file', kwargs={'filename': os.path.basename(saved_path)})
    )
    if media_url.startswith('http://') and not settings.DEBUG:
        # Facebook/Zalo yêu cầu URL tải được từ internet; http trên production
        # thường là dấu hiệu cấu hình sai proxy và sẽ khiến gửi thất bại.
        logger.warning('Attachment URL không phải https: %s', media_url)

    success, response_data = send_attachment_by_channel(
        conversation.channel,
        conversation.user_id,
        media_url,
        media_type='image',
        conversation=conversation,
        user=request.user if request.user.is_authenticated else None,
    )

    if not success:
        # Xoá file đã lưu để không đọng rác khi gửi thất bại.
        try:
            default_storage.delete(saved_path)
        except Exception:
            logger.warning('Không xoá được file tạm %s', saved_path)
        return JsonResponse({
            'ok': False,
            'error': response_data.get('error', 'Không gửi được ảnh tới kênh.'),
            'details': response_data,
        }, status=502)

    ts = now_utc()
    attachment_payload = [{'type': 'image', 'url': media_url}]
    raw = dict(response_data or {})
    raw.update({
        'source': 'agent',
        'sent_at': ts.isoformat(),
        'attachment_url': media_url,
    })
    metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    if conversation.channel == 'facebook' and metadata.get('page_id'):
        raw['page_id'] = metadata.get('page_id')
    elif conversation.channel == 'zalo' and metadata.get('oa_id'):
        raw['oa_id'] = metadata.get('oa_id')

    with transaction.atomic():
        agent_msg = Message.objects.create(
            company=conversation.company,
            session_id=session_id,
            direction='out',
            type='image',
            text='[Image]',
            attachments=attachment_payload,
            raw=raw,
            ts=ts,
        )

        conversation.last_message_at = ts
        conversation.last_agent_reply_at = ts
        conversation.save(update_fields=['last_message_at', 'last_agent_reply_at'])

        lead = find_latest_open_lead_for_conversation(conversation)
        if lead:
            mark_first_human_followup(
                lead,
                source='api_send_attachment',
                actor_type='human',
                metadata={'message_id': str(agent_msg.id)},
            )

        message_data = {
            'id': str(agent_msg.id),
            'session_id': session_id,
            'direction': 'out',
            'type': 'image',
            'text': '[Image]',
            'attachments': attachment_payload,
            'raw': raw,
            'ts': ts.isoformat(),
            'created_at': agent_msg.created_at.isoformat(),
        }
        sync_broadcast_message_to_websocket(session_id, message_data)

    return JsonResponse({
        'ok': True,
        'message_id': str(agent_msg.id),
        'url': media_url,
        'timestamp': ts.isoformat(),
    })


@require_GET
def serve_agent_upload(request, filename):
    """Phục vụ ảnh nhân viên vừa gửi, cho Facebook/Zalo tải về.

    Không yêu cầu đăng nhập vì server của Facebook/Zalo tải file này ẩn danh —
    tên file là 32 ký tự hex ngẫu nhiên (uuid4) nên URL đóng vai trò khoá truy
    cập, giống cách CDN của các nền tảng đó hoạt động. View chỉ đọc trong
    ``MEDIA_ROOT/agent_uploads`` và chỉ nhận tên file khớp ``UPLOAD_NAME_RE``.
    """
    if not UPLOAD_NAME_RE.match(filename or ''):
        raise Http404('Không tìm thấy file')

    relative_path = f'{UPLOAD_SUBDIR}/{filename}'
    if not default_storage.exists(relative_path):
        raise Http404('Không tìm thấy file')

    extension = os.path.splitext(filename)[1].lower()
    response = FileResponse(
        default_storage.open(relative_path, 'rb'),
        content_type=UPLOAD_EXT_CONTENT_TYPES.get(extension, 'application/octet-stream'),
    )
    response['Cache-Control'] = 'public, max-age=604800'
    response['X-Content-Type-Options'] = 'nosniff'
    # Cố ý KHÔNG chặn trong robots.txt: bộ tải file của Facebook/Zalo phải fetch
    # được URL này. Chặn crawl còn làm crawler không đọc nổi chính thẻ noindex.
    response['X-Robots-Tag'] = 'noindex, nofollow, noarchive'
    return response
