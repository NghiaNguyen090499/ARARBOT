"""
Utility functions for Flowise API integration
"""
import logging
import re
from urllib.parse import urlparse

import requests
from django.conf import settings

from .network_security import build_flowise_chatmessage_url, validate_outbound_url

logger = logging.getLogger(__name__)


def delete_flowise_session(chatflow_id, chat_id=None, session_id=None):
    """
    Xóa session lịch sử từ Flowise API
    
    Args:
        chatflow_id: Flow ID (chatflowId) của Flowise
        chat_id: Chat ID (optional, nếu có)
        session_id: Session ID (optional, nếu có)
        
    Returns:
        tuple: (success: bool, error_message: str)
    """
    try:
        flowise_base_url = str(getattr(settings, 'FLOWISE_API_BASE', '') or '').strip()
        api_token = str(getattr(settings, 'FLOWISE_API_TOKEN', '') or '').strip()
        if not flowise_base_url:
            return False, "Missing FLOWISE_API_BASE"
        if not api_token:
            return False, "Missing FLOWISE_API_TOKEN"

        url = build_flowise_chatmessage_url(flowise_base_url, str(chatflow_id or ""))
        if not url:
            return False, "Invalid Flowise URL configuration"

        flowise_scheme = urlparse(url).scheme.lower()
        allowed_flowise_schemes = ("https", "http") if settings.DEBUG or flowise_scheme == "http" else ("https",)
        ok_url, reason = validate_outbound_url(
            url,
            allowed_schemes=allowed_flowise_schemes,
            allowed_hosts=getattr(settings, "FLOWISE_ALLOWED_HOSTS", []),
            allow_private_hosts=bool(getattr(settings, "FLOWISE_ALLOW_PRIVATE_HOSTS", False)),
        )
        if not ok_url:
            logger.error("Blocked Flowise delete URL url=%s reason=%s", url, reason)
            return False, f"Blocked Flowise URL: {reason}"
        
        # Xây dựng query parameters
        params = {}
        if chat_id:
            params['chatId'] = chat_id
        if session_id:
            params['sessionId'] = session_id
        
        headers = {
            'Authorization': f'Bearer {api_token}',
            'Accept': 'application/json'
        }
        
        logger.info(f"🗑️ Deleting Flowise session: url={url}, params={params}")
        
        response = requests.delete(
            url,
            params=params,
            headers=headers,
            timeout=30
        )
        
        if response.status_code == 200:
            logger.info(f"✅ Successfully deleted Flowise session: chatflow_id={chatflow_id}, chat_id={chat_id}, session_id={session_id}")
            return True, None
        elif response.status_code == 404:
            error_msg = f"Session not found in Flowise (404)"
            logger.warning(f"⚠️ {error_msg}: chatflow_id={chatflow_id}, chat_id={chat_id}, session_id={session_id}")
            return False, error_msg
        else:
            error_text = response.text[:200] if response.text else 'Unknown error'
            error_msg = f"Flowise API error: {response.status_code} - {error_text}"
            logger.error(f"❌ {error_msg}: chatflow_id={chatflow_id}, chat_id={chat_id}, session_id={session_id}")
            return False, error_msg
            
    except requests.exceptions.Timeout:
        error_msg = "Flowise API timeout"
        logger.error(f"❌ {error_msg}: chatflow_id={chatflow_id}")
        return False, error_msg
    except requests.exceptions.RequestException as e:
        error_msg = f"Flowise API request error: {str(e)}"
        logger.error(f"❌ {error_msg}: chatflow_id={chatflow_id}")
        return False, error_msg
    except Exception as e:
        error_msg = f"Unexpected error deleting Flowise session: {str(e)}"
        logger.error(f"❌ {error_msg}: chatflow_id={chatflow_id}", exc_info=True)
        return False, error_msg


BRAND_HEADING_PATTERN = re.compile(r'[-–—]{2,}\s*\[(.+?)\]\s*[-–—]{2,}$')
LIST_ITEM_PATTERN = re.compile(r'^(\d+)\.\s*(.+)$')
PRICE_LINE_PATTERN = re.compile(r'^([0-9\.\,\s]+)\s*(vnđ|vnd)$', re.IGNORECASE)


def format_flowise_message(raw_text):
    """
    Chuẩn hóa định dạng text Flowise để hiển thị đồng nhất ở mọi kênh.
    """
    if not raw_text:
        return raw_text

    text = str(raw_text).replace('\r\n', '\n')
    lines = text.split('\n')
    formatted_lines = []
    last_item_index = None

    for line in lines:
        stripped = line.strip()

        # Bỏ ký tự quote markdown
        if stripped.startswith('>'):
            stripped = stripped.lstrip('> ').strip()

        if not stripped:
            if formatted_lines and formatted_lines[-1] == '':
                continue
            formatted_lines.append('')
            last_item_index = None
            continue

        # Tiêu đề hãng dạng ---- [Brand] -----
        brand_match = BRAND_HEADING_PATTERN.fullmatch(stripped)
        if brand_match:
            formatted_lines.append(f"**{brand_match.group(1).strip()}**")
            last_item_index = None
            continue

        # Mục sản phẩm dạng "1. ..."
        item_match = LIST_ITEM_PATTERN.match(stripped)
        if item_match:
            formatted_lines.append(f"{item_match.group(1)}. {item_match.group(2).strip()}")
            last_item_index = len(formatted_lines) - 1
            continue

        # Dòng giá đứng riêng "4,850,000 VNĐ"
        price_candidate = stripped.rstrip('. ')
        price_match = PRICE_LINE_PATTERN.match(price_candidate)
        if price_match and last_item_index is not None:
            amount = price_match.group(1).strip()
            formatted_price = f"{amount} VNĐ"
            formatted_lines[last_item_index] = (
                f"{formatted_lines[last_item_index]} · **{formatted_price}**"
            )
            continue

        # Mặc định: gom khoảng trắng nhưng giữ nội dung
        formatted_lines.append(' '.join(stripped.split()))
        last_item_index = None

    # Xóa dòng trắng dư thừa
    cleaned_lines = []
    previous_blank = True
    for line in formatted_lines:
        if line.strip():
            cleaned_lines.append(line)
            previous_blank = False
        else:
            if not previous_blank:
                cleaned_lines.append('')
            previous_blank = True

    return '\n'.join(cleaned_lines).strip()


def strip_markdown(text):
    """
    Loại bỏ markdown formatting để hiển thị trên các kênh không hỗ trợ markdown (Facebook Messenger, etc.)
    
    Removes:
    - **bold** -> bold
    - *italic* -> italic
    - __underline__ -> underline
    - ~~strikethrough~~ -> strikethrough
    - `code` -> code
    - [link](url) -> link
    - # headers -> headers
    """
    if not text:
        return text
    
    result = str(text)
    
    # Remove bold: **text** or __text__
    result = re.sub(r'\*\*(.+?)\*\*', r'\1', result)
    result = re.sub(r'__(.+?)__', r'\1', result)
    
    # Remove italic: *text* or _text_ (single)
    result = re.sub(r'(?<!\*)\*([^*]+)\*(?!\*)', r'\1', result)
    result = re.sub(r'(?<!_)_([^_]+)_(?!_)', r'\1', result)
    
    # Remove strikethrough: ~~text~~
    result = re.sub(r'~~(.+?)~~', r'\1', result)
    
    # Remove inline code: `text`
    result = re.sub(r'`(.+?)`', r'\1', result)
    
    # Remove links: [text](url) -> text
    result = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', result)
    
    # Remove headers: # Header -> Header
    result = re.sub(r'^#{1,6}\s*', '', result, flags=re.MULTILINE)
    
    # Remove blockquote: > text -> text
    result = re.sub(r'^>\s*', '', result, flags=re.MULTILINE)
    
    return result.strip()
