import re
from urllib.parse import urlparse

from django import template
from django.utils.html import conditional_escape
from django.utils.safestring import mark_safe

register = template.Library()

BOLD_PATTERN = re.compile(r"\*\*(.+?)\*\*")
ATTACHMENT_PLACEHOLDERS = {'[Image]', '[Attachment]', '[No text]'}

WORKSPACE_ROLE_LABELS = {
    'admin': 'Chủ workspace',
    'manager': 'Quản lý bot',
    'agent': 'Nhân viên CSKH',
    'viewer': 'Chỉ xem',
}


@register.filter(name='can_manage_workspace')
def can_manage_workspace(user):
    """Dùng cho điều hướng; quyền thật vẫn luôn được kiểm tra lại ở view/API."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if getattr(user, 'is_superuser', False):
        return True

    from core.admin_models import get_user_company
    from core.company_scope import can_manage_company

    company = get_user_company(user)
    return can_manage_company(user, company)


@register.filter(name='workspace_role_label')
def workspace_role_label(role):
    role_key = getattr(role, 'role', role)
    return WORKSPACE_ROLE_LABELS.get(str(role_key or ''), str(role_key or ''))


def _format_basic_markdown(value: str) -> str:
    """Convert very simple markdown (**bold**) and newlines to HTML."""
    if not value:
        return '[No text]'

    escaped = conditional_escape(value)
    # Bold (**text**)
    formatted = BOLD_PATTERN.sub(r'<strong>\1</strong>', escaped)
    # Preserve line breaks
    formatted = formatted.replace('\n', '<br>')
    return formatted


@register.filter(name='render_message')
def render_message(value):
    """Render chatbot message text with simple markdown and line breaks."""
    formatted = _format_basic_markdown(value or '')
    return mark_safe(formatted)  # nosec


def _is_safe_attachment_url(url):
    if not url:
        return False
    parsed = urlparse(str(url))
    return parsed.scheme in ('http', 'https') or str(url).startswith('/')


def _attachment_url(attachment):
    if isinstance(attachment, str):
        return attachment
    if not isinstance(attachment, dict):
        return ''

    payload = attachment.get('payload') if isinstance(attachment.get('payload'), dict) else {}
    image_data = attachment.get('image_data') if isinstance(attachment.get('image_data'), dict) else {}
    media = attachment.get('media') if isinstance(attachment.get('media'), dict) else {}
    media_image = media.get('image') if isinstance(media.get('image'), dict) else {}

    return (
        attachment.get('url') or
        payload.get('url') or
        image_data.get('url') or
        image_data.get('preview_url') or
        media_image.get('src') or
        media.get('src') or
        attachment.get('file_url') or
        ''
    )


def _is_image_attachment(attachment, url):
    if isinstance(attachment, dict):
        attachment_type = str(attachment.get('type') or '').lower()
        mime_type = str(attachment.get('mime_type') or '').lower()
        if attachment_type == 'image' or mime_type.startswith('image/'):
            return True
        if isinstance(attachment.get('image_data'), dict):
            return True

    path = urlparse(str(url)).path.lower()
    return path.endswith(('.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp'))


def _attachment_label(attachment):
    if isinstance(attachment, dict):
        return attachment.get('name') or attachment.get('filename') or 'Attachment'
    return 'Attachment'


@register.filter(name='render_attachments')
def render_attachments(attachments):
    if not isinstance(attachments, list) or not attachments:
        return ''

    rendered_items = []
    for attachment in attachments:
        url = _attachment_url(attachment)
        if not _is_safe_attachment_url(url):
            continue

        safe_url = conditional_escape(url)
        if _is_image_attachment(attachment, url):
            rendered_items.append(
                '<a class="message-attachment-link" href="{0}" target="_blank" rel="noopener noreferrer" '
                'style="display:inline-flex;width:72px;height:72px;max-width:72px;max-height:72px;'
                'align-items:center;justify-content:center;overflow:hidden;border-radius:8px;">'
                '<img class="message-attachment-image" src="{0}" alt="Image attachment" loading="lazy" '
                'style="width:100%;height:100%;max-width:72px;max-height:72px;object-fit:cover;">'
                '</a>'.format(safe_url)
            )
        else:
            label = conditional_escape(_attachment_label(attachment))
            rendered_items.append(
                '<a class="message-attachment-file" href="{0}" target="_blank" rel="noopener noreferrer">{1}</a>'.format(
                    safe_url,
                    label,
                )
            )

    if not rendered_items:
        return ''

    return mark_safe('<div class="message-attachments">{}</div>'.format(''.join(rendered_items)))  # nosec


@register.filter(name='render_message_content')
def render_message_content(message):
    text = getattr(message, 'text', '') or ''
    attachments = getattr(message, 'attachments', []) or []
    parts = []

    if text.strip() and not (attachments and text.strip() in ATTACHMENT_PLACEHOLDERS):
        parts.append(str(render_message(text)))

    attachments_html = str(render_attachments(attachments))
    if attachments_html:
        parts.append(attachments_html)

    if not parts:
        parts.append(str(render_message(text)))

    return mark_safe(''.join(parts))  # nosec


# Nguồn của ``Customer`` là CharField tự do (không có choices) nên template
# từng in thẳng mã ra trang: mỗi dòng trong /customers/ đeo một nhãn
# "TRANSCRIPT_EXTRACTION". Người dùng không cần biết tên hàm nội bộ, họ cần
# biết thông tin này từ đâu ra.
CUSTOMER_SOURCE_LABELS = {
    'transcript_extraction': 'Đọc từ hội thoại',
    'flowise_webhook': 'Bot AI ghi nhận',
    'manual': 'Nhập tay',
    'import': 'Nhập từ file',
    'widget': 'Widget website',
    'facebook': 'Facebook',
    'zalo': 'Zalo',
    'web': 'Website',
}


@register.filter(name='customer_source_label')
def customer_source_label(value):
    """Nhãn tiếng Việt cho nguồn của một hồ sơ khách."""
    code = str(value or '').strip().lower()
    if not code:
        return ''
    return CUSTOMER_SOURCE_LABELS.get(code, code.replace('_', ' ').capitalize())
