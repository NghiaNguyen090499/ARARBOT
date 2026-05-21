"""
Image extraction helpers for turning customer images into text context.
"""
from __future__ import annotations

import base64
import json
import logging
from urllib.parse import urlparse

import requests
from django.conf import settings

from .network_security import validate_outbound_url

logger = logging.getLogger(__name__)


IMAGE_EXTRACTION_SYSTEM_PROMPT = """
Ban la dich vu OCR va trich xuat noi dung anh cho chatbot ban dien thoai MobileCity.
Nhiem vu cua ban la doc anh, trich xuat chu/san pham/thong tin nhin thay duoc.
Khong tu van ban hang, khong tra loi khach, khong bia thong tin khong thay trong anh.

Tra ve duy nhat mot JSON object hop le voi schema:
{
  "image_type": "product|screenshot|invoice|repair_issue|other|unknown",
  "summary": "Mo ta ngan gon nhung gi thay trong anh",
  "ocr_text": "Toan bo chu doc duoc trong anh, giu nguyen neu co the",
  "detected_products": ["Ten san pham/model neu thay"],
  "brand": "Thuong hieu neu thay",
  "storage": "Dung luong/bo nho neu thay",
  "color": "Mau sac neu thay",
  "condition": "Tinh trang may/loi ngoai quan neu thay",
  "visible_issues": ["Loi, vet xuoc, vo man, thong bao loi neu thay"],
  "confidence": 0.0,
  "needs_human_review": false
}
""".strip()


def _attachment_url(attachment):
    if isinstance(attachment, str):
        return attachment.strip()
    if not isinstance(attachment, dict):
        return ""

    payload = attachment.get("payload") if isinstance(attachment.get("payload"), dict) else {}
    image_data = attachment.get("image_data") if isinstance(attachment.get("image_data"), dict) else {}
    media = attachment.get("media") if isinstance(attachment.get("media"), dict) else {}
    media_image = media.get("image") if isinstance(media.get("image"), dict) else {}

    return (
        attachment.get("url")
        or payload.get("url")
        or image_data.get("url")
        or image_data.get("preview_url")
        or media_image.get("src")
        or attachment.get("file_url")
        or ""
    ).strip()


def _looks_like_image_attachment(attachment, url):
    if isinstance(attachment, dict):
        attachment_type = str(attachment.get("type") or "").lower()
        mime_type = str(attachment.get("mime_type") or "").lower()
        if attachment_type == "image" or mime_type.startswith("image/"):
            return True
    return url.lower().split("?", 1)[0].endswith((".jpg", ".jpeg", ".png", ".webp", ".gif"))


def _detect_mime(content_type, content):
    content_type = (content_type or "").split(";", 1)[0].strip().lower()
    if content_type.startswith("image/"):
        return content_type
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return "image/webp"
    if content.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    return ""


def _download_image_as_data_url(url):
    ok_url, reason = validate_outbound_url(url, allowed_schemes=("https", "http"))
    if not ok_url:
        raise ValueError(f"Blocked image URL: {reason}")

    max_bytes = int(getattr(settings, "IMAGE_EXTRACTION_MAX_IMAGE_BYTES", 5242880))
    timeout = int(getattr(settings, "IMAGE_EXTRACTION_TIMEOUT", 30))

    with requests.get(url, stream=True, timeout=timeout) as response:
        final_url = getattr(response, "url", url)
        ok_final_url, final_reason = validate_outbound_url(
            final_url,
            allowed_schemes=("https", "http"),
        )
        if not ok_final_url:
            raise ValueError(f"Blocked redirected image URL: {final_reason}")

        response.raise_for_status()

        content_length = response.headers.get("Content-Length")
        if content_length and int(content_length) > max_bytes:
            raise ValueError("Image is larger than configured extraction limit")

        chunks = []
        total = 0
        for chunk in response.iter_content(chunk_size=65536):
            if not chunk:
                continue
            total += len(chunk)
            if total > max_bytes:
                raise ValueError("Image is larger than configured extraction limit")
            chunks.append(chunk)

    content = b"".join(chunks)
    mime_type = _detect_mime(response.headers.get("Content-Type"), content)
    if not mime_type:
        raise ValueError("Downloaded attachment is not a supported image")

    encoded = base64.b64encode(content).decode("ascii")
    return f"data:{mime_type};base64,{encoded}", mime_type, len(content)


def _parse_json_response(content):
    text = (content or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            return json.loads(text[start : end + 1])
        raise


def _call_openrouter_image_extraction(data_url, user_text):
    api_key = str(getattr(settings, "OPENROUTER_API_KEY", "") or "").strip()
    if not api_key:
        raise ValueError("OPENROUTER_API_KEY is not configured")

    api_url = str(getattr(settings, "IMAGE_EXTRACTION_API_URL", "") or "").strip()
    model = str(getattr(settings, "IMAGE_EXTRACTION_MODEL", "") or "").strip()
    timeout = int(getattr(settings, "IMAGE_EXTRACTION_TIMEOUT", 30))

    ok_url, reason = validate_outbound_url(
        api_url,
        allowed_schemes=("https",),
        allowed_hosts=["openrouter.ai"],
    )
    if not ok_url:
        raise ValueError(f"Blocked image extraction API URL: {reason}")

    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": IMAGE_EXTRACTION_SYSTEM_PROMPT,
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": (
                            "Text khach gui kem anh: "
                            f"{user_text.strip() if user_text else '(khach khong nhap text)'}"
                        ),
                    },
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": data_url,
                        },
                    },
                ],
            },
        ],
        "temperature": 0,
        "max_tokens": 900,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "HTTP-Referer": "https://chat.mobilecity.vn",
        "X-Title": "ChatDash MobileCity",
    }

    response = requests.post(api_url, json=payload, headers=headers, timeout=timeout)
    if response.status_code >= 400:
        raise ValueError(f"Image extraction API error {response.status_code}: {response.text[:300]}")

    data = response.json()
    choices = data.get("choices") if isinstance(data, dict) else None
    if not choices:
        raise ValueError("Image extraction API returned no choices")

    message = choices[0].get("message") if isinstance(choices[0], dict) else {}
    content = message.get("content") if isinstance(message, dict) else ""
    if isinstance(content, list):
        content = "\n".join(str(item.get("text", "")) for item in content if isinstance(item, dict))
    result = _parse_json_response(str(content or ""))
    if not isinstance(result, dict):
        raise ValueError("Image extraction response is not a JSON object")

    return result


def _format_list(value):
    if isinstance(value, list):
        return ", ".join(str(item).strip() for item in value if str(item).strip())
    if value:
        return str(value).strip()
    return ""


def _format_extraction(index, result):
    lines = [f"Ảnh {index}:"]
    field_labels = [
        ("image_type", "Loại ảnh"),
        ("summary", "Tóm tắt"),
        ("ocr_text", "OCR"),
        ("detected_products", "Sản phẩm/model thấy được"),
        ("brand", "Thương hiệu"),
        ("storage", "Dung lượng"),
        ("color", "Màu sắc"),
        ("condition", "Tình trạng"),
        ("visible_issues", "Lỗi/thông tin bất thường"),
        ("confidence", "Độ tin cậy"),
        ("needs_human_review", "Cần nhân viên kiểm tra"),
    ]
    for field, label in field_labels:
        value = _format_list(result.get(field))
        if value:
            lines.append(f"- {label}: {value}")
    return "\n".join(lines)


def extract_image_context_from_attachments(attachments, *, user_text="", session_id=""):
    """
    Extract text context from image attachments.

    Returns:
        tuple[str, list[dict]]: formatted context for Flowise and structured details for logs.
    """
    if not getattr(settings, "IMAGE_EXTRACTION_ENABLED", False):
        return "", []

    max_images = int(getattr(settings, "IMAGE_EXTRACTION_MAX_IMAGES", 2))
    image_urls = []
    for attachment in attachments or []:
        url = _attachment_url(attachment)
        if url and _looks_like_image_attachment(attachment, url):
            image_urls.append(url)
        if len(image_urls) >= max_images:
            break

    if not image_urls:
        return "", []

    formatted_sections = []
    details = []
    model = str(getattr(settings, "IMAGE_EXTRACTION_MODEL", "") or "")

    for index, url in enumerate(image_urls, start=1):
        host = urlparse(url).hostname or "unknown"
        try:
            data_url, mime_type, image_bytes = _download_image_as_data_url(url)
            result = _call_openrouter_image_extraction(data_url, user_text)
            details.append(
                {
                    "index": index,
                    "status": "ok",
                    "provider": "openrouter",
                    "model": model,
                    "source_host": host,
                    "mime_type": mime_type,
                    "bytes": image_bytes,
                    "result": result,
                }
            )
            formatted_sections.append(_format_extraction(index, result))
        except Exception as exc:
            logger.warning(
                "Image extraction failed session=%s image_index=%s host=%s error=%s",
                session_id or "N/A",
                index,
                host,
                str(exc),
            )
            details.append(
                {
                    "index": index,
                    "status": "error",
                    "provider": "openrouter",
                    "model": model,
                    "source_host": host,
                    "error": str(exc)[:300],
                }
            )

    return "\n\n".join(formatted_sections).strip(), details
