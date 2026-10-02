"""
Flowise Log Utils
Lưu và quản lý Flowise execution logs
"""
import logging
import json
import re
from core.models import FlowiseLog
from core.kpi import (
    analyze_bot_collection_asks,
    extract_ai_metadata,
    extract_ai_usage,
    record_ai_usage_cost,
    record_kpi_event,
)

logger = logging.getLogger(__name__)


_PRODUCT_KEYWORDS = [
    'iphone', 'samsung', 'xiaomi', 'redmi', 'realme', 'vivo', 'oppo', 'nokia',
    'honor', 'huawei', 'oneplus', 'sony', 'pixel', 'galaxy', 'asus', 'rog',
    'poco', 'infinix', 'tecno', 'motorola', 'lenovo', 'google',
]
_PRODUCT_HINTS = [
    'giá', 'còn', 'có hàng', 'tồn', 'ship', 'giao', 'mua', 'đặt', 'giữ',
]
_POLICY_ACCOUNT_PATTERN = re.compile(
    r'(số\s*tài\s*khoản|số\s*tk|stk|tài\s*khoản)[^0-9]{0,20}([0-9]{8,})',
    re.IGNORECASE
)
_PRICE_PATTERN = re.compile(r'\d{1,3}(?:\.\d{3})+\s*VNĐ', re.IGNORECASE)
_TOOL_META_PATTERN = re.compile(
    r'meta:\s*count=(\d+)\s*,\s*intent=([a-z_]+)(?:\s*,\s*mode=([a-z_]+))?',
    re.IGNORECASE
)


def _extract_customer_text(question: str) -> str:
    if not question:
        return ''
    match = re.search(r'content\s*từ\s*khách\s*hàng:\s*(.*)$', question, re.IGNORECASE | re.DOTALL)
    if match:
        return match.group(1).strip()
    return question.strip()


def _looks_like_product_query(question: str) -> bool:
    text = _extract_customer_text(question).lower()
    if not text:
        return False
    if any(keyword in text for keyword in _PRODUCT_KEYWORDS):
        return True
    return any(keyword in text for keyword in _PRODUCT_HINTS)


def _collect_used_tools(payload):
    tools = []

    def walk(node):
        if isinstance(node, dict):
            if isinstance(node.get('usedTools'), list):
                tools.extend(node['usedTools'])
            if isinstance(node.get('calledTools'), list):
                tools.extend(node['calledTools'])
            if isinstance(node.get('tool_calls'), list):
                for call in node['tool_calls']:
                    tools.append({
                        'tool': call.get('name'),
                        'toolInput': call.get('args'),
                        'toolOutput': None,
                        '_request_only': True,
                    })
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(payload)
    return tools


def _tool_name(tool):
    return (tool.get('tool') or tool.get('name') or '') if isinstance(tool, dict) else ''


def _tool_output_text(tool):
    if not isinstance(tool, dict):
        return ''
    for key in ('toolOutput', 'output', 'result', 'observation'):
        if key not in tool:
            continue
        value = tool.get(key)
        if value is None:
            continue
        if isinstance(value, str):
            text = value.strip()
        elif isinstance(value, (dict, list)):
            if not value:
                continue
            try:
                text = json.dumps(value, ensure_ascii=False)
            except (TypeError, ValueError):
                text = str(value).strip()
        else:
            text = str(value).strip()
        if text and text.lower() not in {'none', 'null', 'undefined'}:
            return text
    return ''


def _select_primary_tool(tools):
    executable_tools = [tool for tool in tools if not tool.get('_request_only')]
    if not executable_tools:
        return None

    sql_tools = [tool for tool in executable_tools if _tool_name(tool) == 'sql_sum']
    preferred = sql_tools or executable_tools
    for tool in preferred:
        if _tool_output_text(tool):
            return tool
    return preferred[0]


def _has_tool_output_for_name(tools, tool_name):
    for candidate in tools:
        if candidate.get('_request_only'):
            continue
        if tool_name and _tool_name(candidate) != tool_name:
            continue
        if _tool_output_text(candidate):
            return True
    return False


def _extract_tool_meta(tool_output: str):
    if not tool_output:
        return {}
    match = _TOOL_META_PATTERN.search(tool_output)
    if not match:
        return {}
    return {
        'count': int(match.group(1)),
        'intent': match.group(2).lower(),
        'mode': match.group(3).lower() if match.group(3) else '',
    }


def analyze_flowise_log(question, response_text, response_status, is_error, error_message, full_response=None):
    flags = set()
    summary_parts = []

    # System error
    if is_error or (response_status and int(response_status) != 200) or error_message:
        flags.add('system_error')

    tools = _collect_used_tools(full_response or {})
    tool = _select_primary_tool(tools)

    tool_name = _tool_name(tool)
    tool_input = ''
    tool_output = _tool_output_text(tool)
    if tool:
        tool_input = tool.get('toolInput') or tool.get('input') or ''
        if isinstance(tool_input, dict):
            tool_input = tool_input.get('input') or str(tool_input)

    meta = _extract_tool_meta(tool_output)
    if not meta and tools:
        for candidate in tools:
            output = _tool_output_text(candidate)
            meta = _extract_tool_meta(output)
            if meta:
                break
    count = meta.get('count')
    intent = meta.get('intent', '')
    mode = meta.get('mode', '')

    if intent:
        summary_parts.append(f"intent={intent}")
    if tool_name:
        summary_parts.append(f"tool={tool_name}({tool_input})")
    if count is not None:
        summary_parts.append(f"count={count}")
    if mode:
        summary_parts.append(f"mode={mode}")

    response_text = response_text or ''
    response_lower = response_text.lower()

    if not response_text.strip():
        flags.add('empty_response')

    if _looks_like_product_query(question) and not tools:
        flags.add('missing_tool_call')

    # Flowise can include an early usedTools entry with toolOutput=None, then a
    # later entry for the same tool containing the real result. Only flag once
    # every executable entry for that tool is actually missing output.
    if tool and not tool_output and not _has_tool_output_for_name(tools, tool_name):
        flags.add('tool_output_missing')
    if count == 0:
        flags.add('count_zero')

    if mode == 'suggest' and count is not None:
        bullet_count = len(re.findall(r'^\s*•', response_text, flags=re.MULTILINE))
        if bullet_count < count:
            flags.add('suggest_incomplete')

    if count == 0 and re.search(r'có sẵn|đang có|còn hàng', response_lower):
        flags.add('empty_result_but_says_in_stock')

    if count and count > 0 and re.search(r'tạm hết|chưa về hàng|hết hàng', response_lower):
        flags.add('has_stock_but_says_out')

    if _POLICY_ACCOUNT_PATTERN.search(response_text):
        flags.add('policy_violation')

    if not tools and _PRICE_PATTERN.search(response_text):
        flags.add('missing_tool_call')

    snippet = re.sub(r'\s+', ' ', response_text).strip()
    if snippet:
        if len(snippet) > 160:
            snippet = snippet[:160].rstrip() + '…'
        summary_parts.append(f"reply={snippet}")

    summary = ' | '.join(summary_parts) if summary_parts else ''
    return list(flags), summary


def _company_id_for_session(session_id):
    """
    Công ty sở hữu log, suy từ hội thoại cùng session.

    Trả ``None`` khi không tra được — log vẫn được lưu để debug nhưng sẽ không
    hiện trên UI của bất kỳ công ty nào (fail-closed), thay vì rơi về công ty
    mặc định và lộ dữ liệu sang tenant khác.
    """
    if not session_id:
        return None
    from core.models import Conversation

    return (
        Conversation.objects.filter(session_id=session_id)
        .values_list('company_id', flat=True)
        .first()
    )


def save_flowise_log(session_id, question, response_data, response_status=200,
                     response_time_ms=0, is_error=False, error_message=''):
    """
    Lưu Flowise execution log vào database
    
    Args:
        session_id: Session ID (format: zalo:user_id)
        question: Câu hỏi gửi đến Flowise
        response_data: Dict response từ Flowise API
        response_status: HTTP status code
        response_time_ms: Thời gian phản hồi (ms)
        is_error: Có lỗi không
        error_message: Thông báo lỗi
    
    Returns:
        FlowiseLog instance
    """
    try:
        # Extract user_id từ session_id
        zalo_user_id = ''
        channel = 'web'
        if session_id and ':' in session_id:
            parts = session_id.split(':', 1)
            channel = parts[0]
            zalo_user_id = parts[1] if len(parts) > 1 else ''
        
        # Extract data from response
        data = response_data if isinstance(response_data, dict) else {}
        
        # Response text
        response_text = (
            data.get('text') or
            data.get('response') or
            data.get('message') or
            data.get('answer') or
            ''
        )
        if not isinstance(response_text, str):
            response_text = str(response_text)
        
        # Response keys
        response_keys = list(data.keys()) if isinstance(data, dict) else []
        
        # Source documents
        source_docs = data.get('sourceDocuments') or data.get('source_documents') or []
        
        # SQL data
        sql_query = data.get('sqlQuery') or data.get('sql') or data.get('query') or ''
        sql_result = data.get('sqlResult') or data.get('result') or []
        if sql_result and not sql_query:
            sql_result = []  # Only save result if there's a query
        
        # Agent flow data
        agent_flow_data = data.get('agentFlowExecutedData') or []
        agent_reasoning = data.get('agentReasoning') or data.get('reasoning') or []
        
        # Chat history count
        chat_history = data.get('chatHistory') or data.get('history') or []
        chat_history_count = len(chat_history) if isinstance(chat_history, list) else 0
        
        # Token usage
        token_usage = data.get('usageMetadata') or data.get('usage') or data.get('tokenUsage') or {}
        token_usage_payload = extract_ai_usage(
            data,
            token_usage if isinstance(token_usage, dict) else {},
        )
        ai_metadata = extract_ai_metadata(data, token_usage_payload)
        
        # Analyze log for flags and summary
        issue_flags, analysis_summary = analyze_flowise_log(
            question=question,
            response_text=response_text,
            response_status=response_status,
            is_error=is_error,
            error_message=error_message,
            full_response=data,
        )

        # Create log entry
        log = FlowiseLog.objects.create(
            company_id=_company_id_for_session(session_id),
            session_id=session_id or '',
            zalo_user_id=zalo_user_id,
            channel=channel,
            chatflow_id=ai_metadata.get('chatflow_id', ''),
            provider=ai_metadata.get('provider', ''),
            model_name=ai_metadata.get('model_name', ''),
            question=question or '',
            response_text=response_text,
            response_status=response_status,
            response_keys=response_keys,
            source_documents=source_docs,
            sql_query=sql_query,
            sql_result=sql_result if isinstance(sql_result, list) else [],
            agent_flow_data=agent_flow_data if isinstance(agent_flow_data, list) else [],
            agent_reasoning=agent_reasoning if isinstance(agent_reasoning, list) else [],
            chat_history_count=chat_history_count,
            token_usage=token_usage_payload,
            full_response=data,
            is_error=is_error,
            error_message=error_message,
            response_time_ms=response_time_ms,
            issue_flags=issue_flags,
            analysis_summary=analysis_summary,
        )
        record_ai_usage_cost(
            flowise_log=log,
            response_data=data,
            token_usage=token_usage_payload,
            session_id=session_id or '',
        )
        if issue_flags:
            record_kpi_event(
                'conversation_flagged',
                session_id=session_id or '',
                actor_type='system',
                source='flowise_log_analysis',
                metadata={
                    'flowise_log_id': str(log.id),
                    'issue_flags': issue_flags,
                    'analysis_summary': analysis_summary,
                },
                created_at=log.created_at,
            )
        analyze_bot_collection_asks(
            session_id=session_id or '',
            response_text=response_text,
            source='flowise_log',
        )
        
        logger.info(f"📝 Flowise log saved: {log.id} (session: {session_id})")
        return log
        
    except Exception as e:
        logger.error(f"❌ Failed to save Flowise log: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        return None
