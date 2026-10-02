"""
Flowise Logs Views
View và quản lý Flowise execution logs
"""
import csv
import json
import re
from datetime import timedelta
from difflib import SequenceMatcher
from pathlib import Path
import requests
from django.shortcuts import render, get_object_or_404
from django.http import Http404, HttpResponse, JsonResponse
from django.views.decorators.http import require_http_methods
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.core.serializers.json import DjangoJSONEncoder
from django.db.models import Avg, Q
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.conf import settings

from core.company_scope import (
    assert_company_object,
    company_required,
    require_manage_company,
    scope_queryset,
)
from core.external_integrations import get_company_flowise_config
from core.models import FlowiseLog
from core.flowise_log_utils import analyze_flowise_log
from core.network_security import build_flowise_prediction_url, validate_outbound_url


_PRICE_REFERENCE_CACHE = None
_PRICE_REFERENCE_INDEX = None
_PRICE_REFERENCE_INDEX_STRIPPED = None
_PRICE_REFERENCE_INDEX_STRIPPED_CONN = None
_PRICE_REFERENCE_INDEX_BASE = None
_PRICE_REFERENCE_INDEX_NO_BRAND = None
_PRICE_REFERENCE_MTIME = None

_CONDITION_WORD_PATTERN = re.compile(r'\b(?:cũ|cu)\b', re.IGNORECASE)
_CONNECTIVITY_PATTERN = re.compile(r'\b(?:4\s*g|5\s*g)\b', re.IGNORECASE)
_VARIANT_WORD_PATTERN = re.compile(r'\b(?:pro\s*max|promax|max|pro|plus|mini|ultra)\b', re.IGNORECASE)
_INTENT_WORD_PATTERN = re.compile(
    r'\b(?:'
    r'hàng\s*tồn|hang\s*ton|hangton|'
    r'tồn\s*kho|ton\s*kho|tonkho|'
    r'còn\s*hàng|con\s*hang|conhang|'
    r'stock|inventory|'
    r'giá|gia|price|bao\s*nhiêu|bao\s*nhieu|chi\s*phí|chi\s*phi|'
    r'thông\s*tin|thong\s*tin|thongtin|info|chi\s*tiết|chi\s*tiet|'
    r'cấu\s*hình|cau\s*hinh|spec|'
    r'so\s*sánh|so\s*sanh|sosanh|compare|khác\s*nhau|khac\s*nhau'
    r')\b',
    re.IGNORECASE,
)

_BRAND_NAMES = [
    "xiaomi", "vivo", "samsung", "realme", "oppo", "iphone", "honor", "oneplus",
    "tecno", "zte", "google", "nubia", "asus", "sony", "meizu", "motorola",
    "nothing", "vsmart", "huawei", "lg", "nio", "infinix", "lenovo", "apple",
    "nokia", "leeco", "bkav", "gionee", "itel", "ulefone", "unihertz", "poco",
    "tesla", "thành hưng", "blackview", "fairphone", "masstel", "red magic",
    "blu", "meiigoo", "moondrop", "smartisan", "trump",
    "máy",  # Catch generic "máy" if needed, though risk of over-stripping exists, user file has it.
]
_BRAND_NAMES.sort(key=len, reverse=True)
_BRAND_PATTERN = re.compile(r'\b(?:' + '|'.join(map(re.escape, _BRAND_NAMES)) + r')\b', re.IGNORECASE)


def _normalize_product_name(
    name: str,
    strip_condition: bool = False,
    strip_connectivity: bool = False,
    strip_variants: bool = False,
    strip_brand: bool = False,
    strip_intent: bool = False,
) -> str:
    if not name:
        return ''

    def _compact_alpha_digit_spacing(value: str) -> str:
        # Normalize forms like "magic 8" -> "magic8" while keeping "14 pro" intact.
        value = re.sub(r'(?<=[^\W\d_])\s+(?=\d)', '', value, flags=re.UNICODE)
        return re.sub(r'\s+', ' ', value).strip()

    text = str(name).lower()
    text = text.replace('_', ' ').replace('-', ' ')
    text = re.sub(r'[^\w\s]+', ' ', text, flags=re.UNICODE)
    text = _compact_alpha_digit_spacing(text)
    if strip_intent and text:
        text = _INTENT_WORD_PATTERN.sub(' ', text)
        text = _compact_alpha_digit_spacing(text)
    if strip_condition and text:
        text = _CONDITION_WORD_PATTERN.sub(' ', text)
        text = _compact_alpha_digit_spacing(text)
    if strip_connectivity and text:
        text = _CONNECTIVITY_PATTERN.sub(' ', text)
        text = _compact_alpha_digit_spacing(text)
    if strip_variants and text:
        text = _VARIANT_WORD_PATTERN.sub(' ', text)
        text = _compact_alpha_digit_spacing(text)
    if strip_brand and text:
        text = _BRAND_PATTERN.sub(' ', text)
        text = _compact_alpha_digit_spacing(text)
    return text


def _load_price_reference():
    global _PRICE_REFERENCE_CACHE, _PRICE_REFERENCE_INDEX, _PRICE_REFERENCE_INDEX_STRIPPED, _PRICE_REFERENCE_INDEX_STRIPPED_CONN, _PRICE_REFERENCE_INDEX_BASE, _PRICE_REFERENCE_INDEX_NO_BRAND, _PRICE_REFERENCE_MTIME
    path = Path(__file__).resolve().parents[1] / 'price_reference.json'
    if not path.exists():
        _PRICE_REFERENCE_CACHE = []
        _PRICE_REFERENCE_INDEX = {}
        _PRICE_REFERENCE_INDEX_STRIPPED = {}
        _PRICE_REFERENCE_INDEX_STRIPPED_CONN = {}
        _PRICE_REFERENCE_INDEX_BASE = {}
        _PRICE_REFERENCE_INDEX_NO_BRAND = {}
        _PRICE_REFERENCE_MTIME = None
        return _PRICE_REFERENCE_CACHE, _PRICE_REFERENCE_INDEX

    mtime = path.stat().st_mtime
    if _PRICE_REFERENCE_CACHE is None or _PRICE_REFERENCE_MTIME != mtime:
        try:
            with path.open(encoding='utf-8') as handle:
                data = json.load(handle)
        except Exception:
            data = []

        if not isinstance(data, list):
            data = []

        index = {}
        index_stripped = {}
        index_stripped_conn = {}
        index_base = {}
        index_no_brand = {}
        for item in data:
            if not isinstance(item, dict):
                continue
            name = item.get('product_name') or ''
            key = _normalize_product_name(name)
            key_stripped = _normalize_product_name(name, strip_condition=True)
            key_stripped_conn = _normalize_product_name(name, strip_condition=True, strip_connectivity=True)
            key_base = _normalize_product_name(
                name,
                strip_condition=True,
                strip_connectivity=True,
                strip_variants=True,
            )
            key_no_brand = _normalize_product_name(
                name,
                strip_condition=True,
                strip_connectivity=True,
                strip_variants=True,
                strip_brand=True,
            )
            if not key:
                continue
            index.setdefault(key, []).append(item)
            if key_stripped:
                index_stripped.setdefault(key_stripped, []).append(item)
            if key_stripped_conn:
                index_stripped_conn.setdefault(key_stripped_conn, []).append(item)
            if key_base:
                index_base.setdefault(key_base, []).append(item)
            if key_no_brand:
                index_no_brand.setdefault(key_no_brand, []).append(item)

        _PRICE_REFERENCE_CACHE = data
        _PRICE_REFERENCE_INDEX = index
        _PRICE_REFERENCE_INDEX_STRIPPED = index_stripped
        _PRICE_REFERENCE_INDEX_STRIPPED_CONN = index_stripped_conn
        _PRICE_REFERENCE_INDEX_BASE = index_base
        _PRICE_REFERENCE_INDEX_NO_BRAND = index_no_brand
        _PRICE_REFERENCE_MTIME = mtime

    return _PRICE_REFERENCE_CACHE, _PRICE_REFERENCE_INDEX


def _detect_brand_in_query(query_norm):
    """Detect if a known brand name is present in the normalized query."""
    if not query_norm:
        return None
    for brand in _BRAND_NAMES:
        if re.search(r'\b' + re.escape(brand) + r'\b', query_norm, re.IGNORECASE):
            return brand
    return None


def _group_matches_by_product(matches):
    """Group matches by product_name, returning ordered list of unique products."""
    seen = {}
    ordered = []
    for item in matches:
        name = item.get('product_name', '')
        if name not in seen:
            seen[name] = {
                'product_name': name,
                'variants': [],
                'min_price': None,
                'max_price': None,
            }
            ordered.append(seen[name])
        group = seen[name]
        group['variants'].append(item)
        price = item.get('reference_price')
        if price is not None:
            if group['min_price'] is None or price < group['min_price']:
                group['min_price'] = price
            if group['max_price'] is None or price > group['max_price']:
                group['max_price'] = price
    return ordered


def _filter_matches(matches, color=None, rom=None):
    """Apply optional color/ROM filters to narrow down matches."""
    if not color and not rom:
        return matches
    filtered = []
    color_norm = color.lower().strip() if color else None
    rom_norm = rom.lower().strip() if rom else None
    for item in matches:
        if color_norm:
            item_color = (item.get('color') or '').lower()
            if color_norm not in item_color and item_color not in color_norm:
                continue
        if rom_norm:
            item_rom = (item.get('rom') or '').lower().replace(' ', '')
            rom_check = rom_norm.replace(' ', '')
            if rom_check not in item_rom and item_rom not in rom_check:
                continue
        filtered.append(item)
    return filtered


_MAX_FUZZY_RESULTS = 30
_MAX_FUZZY_KEY_CANDIDATES = 8
_FUZZY_SIMILARITY_THRESHOLD = 0.75
_FUZZY_SIMILARITY_NO_BRAND_THRESHOLD = 0.73


def _text_similarity(a: str, b: str) -> float:
    """Compute fuzzy similarity score in [0,1] using char + token heuristics."""
    if not a or not b:
        return 0.0
    a_norm = str(a).strip()
    b_norm = str(b).strip()
    if not a_norm or not b_norm:
        return 0.0

    ratio = SequenceMatcher(None, a_norm, b_norm).ratio()
    ratio_compact = SequenceMatcher(None, a_norm.replace(' ', ''), b_norm.replace(' ', '')).ratio()

    token_a = set(a_norm.split())
    token_b = set(b_norm.split())
    token_ratio = 0.0
    if token_a and token_b:
        token_ratio = len(token_a & token_b) / max(len(token_a), len(token_b))

    return max(ratio, ratio_compact, token_ratio)


def _compare_price_reference(ten_san_pham, color=None, rom=None):
    result = {
        'query': ten_san_pham or '',
        'normalized': _normalize_product_name(ten_san_pham),
        'exact_matches': [],
        'exact_matches_before_filter': [],
        'fuzzy_matches': [],
        'grouped_products': [],
        'grouped_products_before_filter': [],
        'match_type': None,
        'found': False,
        'total_before_filter': 0,
        'applied_color': color or '',
        'applied_rom': rom or '',
        'available_colors': [],
        'available_roms': [],
    }

    query_norm = _normalize_product_name(ten_san_pham, strip_intent=True, strip_condition=True)
    query_norm_conn = _normalize_product_name(ten_san_pham, strip_intent=True, strip_condition=True, strip_connectivity=True)
    query_norm_base = _normalize_product_name(
        ten_san_pham,
        strip_intent=True,
        strip_condition=True,
        strip_connectivity=True,
        strip_variants=True,
    )
    query_norm_no_brand = _normalize_product_name(
        ten_san_pham,
        strip_intent=True,
        strip_condition=True,
        strip_connectivity=True,
        strip_variants=True,
        strip_brand=True,
    )
    if query_norm and query_norm != result['normalized']:
        result['normalized_stripped'] = query_norm
    if query_norm_conn and query_norm_conn != query_norm:
        result['normalized_stripped_connectivity'] = query_norm_conn
    if query_norm_base and query_norm_base != query_norm_conn:
        result['normalized_base'] = query_norm_base
    if query_norm_no_brand and query_norm_no_brand != query_norm_base:
        result['normalized_no_brand'] = query_norm_no_brand

    if not query_norm_base:
        return result

    # Detect brand in the original query
    detected_brand = _detect_brand_in_query(query_norm)
    result['detected_brand'] = detected_brand

    _items, index = _load_price_reference()
    stripped_index = _PRICE_REFERENCE_INDEX_STRIPPED or {}
    stripped_conn_index = _PRICE_REFERENCE_INDEX_STRIPPED_CONN or {}
    base_index = _PRICE_REFERENCE_INDEX_BASE or {}
    no_brand_index = _PRICE_REFERENCE_INDEX_NO_BRAND or {}

    # Step 1: Try exact index lookups (most specific first)
    exact = None
    match_type = None

    # Try full normalized match first
    if index.get(query_norm):
        exact = index[query_norm]
        match_type = 'exact'
    # Then stripped condition
    elif stripped_index.get(query_norm):
        exact = stripped_index[query_norm]
        match_type = 'stripped'
    # Then stripped connectivity
    elif stripped_conn_index.get(query_norm_conn):
        exact = stripped_conn_index[query_norm_conn]
        match_type = 'stripped_conn'
    # Then base (strips condition + connectivity + variants)
    elif base_index.get(query_norm_base):
        exact = base_index[query_norm_base]
        match_type = 'base'
    # Only try no_brand if: (a) query has a brand OR (b) no-brand query is long enough
    elif query_norm_no_brand and query_norm_no_brand != query_norm_base:
        # Guard: don't use no_brand_index if result is too short (likely just a number)
        if len(query_norm_no_brand) >= 3 and not query_norm_no_brand.isdigit():
            candidates = no_brand_index.get(query_norm_no_brand, [])
            if candidates:
                exact = candidates
                match_type = 'no_brand'

    if exact:
        result['total_before_filter'] = len(exact)
        result['exact_matches_before_filter'] = exact
        result['grouped_products_before_filter'] = _group_matches_by_product(exact)

        available_colors = set()
        available_roms = set()
        for item in exact:
            if not isinstance(item, dict):
                continue
            color_val = (item.get('color') or '').strip()
            rom_val = (item.get('rom') or '').strip()
            if color_val:
                available_colors.add(color_val)
            if rom_val:
                available_roms.add(rom_val)
        result['available_colors'] = sorted(available_colors, key=lambda v: v.lower())
        result['available_roms'] = sorted(available_roms, key=lambda v: v.lower())

        # Apply color/ROM filters if provided
        filtered = _filter_matches(exact, color=color, rom=rom)
        result['exact_matches'] = filtered
        result['grouped_products'] = _group_matches_by_product(filtered)
        result['match_type'] = match_type
        result['found'] = True
        return result

    # Step 2: Fuzzy similarity match on normalized keys (capped)
    fuzzy = []
    if len(query_norm_base) >= 3:
        scored_keys = []
        for name_norm, name_items in base_index.items():
            if not name_norm or not name_items:
                continue

            # If query already contains a brand, keep fuzzy candidates in same brand space.
            if detected_brand and not re.search(r'\b' + re.escape(detected_brand) + r'\b', name_norm, re.IGNORECASE):
                continue

            score = _text_similarity(query_norm_base, name_norm)
            if score < _FUZZY_SIMILARITY_THRESHOLD and not (
                query_norm_base in name_norm or name_norm in query_norm_base
            ):
                if not detected_brand and query_norm_no_brand and len(query_norm_no_brand) >= 3 and not query_norm_no_brand.isdigit():
                    name_norm_no_brand = _normalize_product_name(name_norm, strip_brand=True)
                    score_no_brand = _text_similarity(query_norm_no_brand, name_norm_no_brand)
                    if score_no_brand >= _FUZZY_SIMILARITY_NO_BRAND_THRESHOLD:
                        score = max(score, score_no_brand * 0.98)
                    else:
                        continue
                else:
                    continue

            scored_keys.append((score, name_norm, name_items))

        if scored_keys:
            scored_keys.sort(key=lambda x: (-x[0], abs(len(x[1]) - len(query_norm_base))))
            seen = set()
            for _, _, name_items in scored_keys[:_MAX_FUZZY_KEY_CANDIDATES]:
                for item in name_items:
                    if not isinstance(item, dict):
                        continue
                    dedupe_key = item.get('ref_id')
                    if dedupe_key is None:
                        dedupe_key = (
                            item.get('product_name'),
                            item.get('color'),
                            item.get('rom'),
                            item.get('reference_price'),
                        )
                    if dedupe_key in seen:
                        continue
                    seen.add(dedupe_key)
                    fuzzy.append(item)
                    if len(fuzzy) >= _MAX_FUZZY_RESULTS:
                        break
                if len(fuzzy) >= _MAX_FUZZY_RESULTS:
                    break

    if fuzzy:
        result['total_before_filter'] = len(fuzzy)
        filtered = _filter_matches(fuzzy, color=color, rom=rom)
        result['fuzzy_matches'] = filtered
        result['grouped_products'] = _group_matches_by_product(filtered)
        result['match_type'] = 'fuzzy'

    return result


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
                    })
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(payload)
    return tools


def _format_tool_value(value):
    if value is None:
        return ''
    if isinstance(value, (dict, list)):
        try:
            return json.dumps(value, ensure_ascii=False, indent=2)
        except Exception:
            return str(value)
    return str(value)


def _extract_sql_sum_details(full_response, agent_flow_data=None):
    """
    Extract detailed sql_sum parsing information from execution payloads.
    This includes the parsed input parameters and output metadata.
    Looks for sql_sum inside full_response (anywhere) and optionally agent_flow_data.
    """
    sql_sum_details = {
        'found': False,
        'raw_input': None,
        'parsed_input': None,
        'raw_output': None,
        'meta': {},
    }
    
    def _apply_tool(tool):
        if not isinstance(tool, dict):
            return False

        tool_name = tool.get('tool') or tool.get('name') or ''
        if tool_name != 'sql_sum':
            return False

        sql_sum_details['found'] = True

        tool_input = tool.get('toolInput')
        if tool_input is None:
            tool_input = tool.get('input')
        if tool_input is None:
            tool_input = tool.get('args')

        if isinstance(tool_input, dict):
            sql_sum_details['raw_input'] = tool_input.get('input', str(tool_input))
        else:
            sql_sum_details['raw_input'] = str(tool_input) if tool_input is not None else ''

        tool_output = tool.get('toolOutput')
        if tool_output is None:
            tool_output = tool.get('output')
        sql_sum_details['raw_output'] = tool_output or ''

        output = sql_sum_details['raw_output'] or ''
        if isinstance(output, str):
            import re
            count_match = re.search(r'count=(\d+)', output)
            intent_match = re.search(r'intent=(\w+)', output)
            mode_match = re.search(r'mode=(\w+)', output)

            if count_match:
                sql_sum_details['meta']['count'] = int(count_match.group(1))
            if intent_match:
                sql_sum_details['meta']['intent'] = intent_match.group(1)
            if mode_match:
                sql_sum_details['meta']['mode'] = mode_match.group(1)

        raw_input_text = sql_sum_details['raw_input'] or ''
        sql_sum_details['parsed_input'] = _parse_nlp_input(raw_input_text)

        return True

    # 1) Search in full_response (any depth)
    if full_response is not None:
        for tool in _collect_used_tools(full_response):
            if _apply_tool(tool):
                return sql_sum_details

    # 2) Fallback: search in agent_flow_data (if provided)
    if agent_flow_data is not None:
        for tool in _collect_used_tools(agent_flow_data):
            if _apply_tool(tool):
                return sql_sum_details
    
    return sql_sum_details


_HTTP_INPUT_KEYS = {
    'url', 'uri', 'endpoint', 'path',
    'method', 'httpMethod',
    'headers', 'header',
    'queryParams', 'query', 'params',
    'body', 'bodyType', 'responseType', 'data',
}
_HTTP_OUTPUT_KEYS = {
    'status', 'statusCode', 'statusText',
    'headers', 'header',
    'data', 'body', 'result', 'output',
}


def _looks_like_http_input(payload):
    return isinstance(payload, dict) and any(key in payload for key in _HTTP_INPUT_KEYS)


def _looks_like_http_output(payload):
    return isinstance(payload, dict) and any(key in payload for key in _HTTP_OUTPUT_KEYS)


def _unwrap_http_payload(payload):
    if not isinstance(payload, dict):
        return payload
    for key in ('http', 'request', 'req'):
        inner = payload.get(key)
        if isinstance(inner, dict):
            return inner
    return payload


def _normalize_http_input(payload):
    if not isinstance(payload, dict):
        return payload
    normalized = dict(payload)
    normalized['method'] = payload.get('method') or payload.get('httpMethod')
    normalized['url'] = payload.get('url') or payload.get('uri') or payload.get('endpoint') or payload.get('path')
    normalized['headers'] = payload.get('headers') if payload.get('headers') is not None else payload.get('header')
    normalized['queryParams'] = (
        payload.get('queryParams')
        if payload.get('queryParams') is not None
        else payload.get('query') if payload.get('query') is not None
        else payload.get('params')
    )
    normalized['responseType'] = payload.get('responseType')
    normalized['bodyType'] = payload.get('bodyType')
    normalized['body'] = payload.get('body') if payload.get('body') is not None else payload.get('data')
    return normalized


def _normalize_http_output(payload):
    if not isinstance(payload, dict):
        return payload
    normalized = dict(payload)
    normalized['status'] = payload.get('status') if payload.get('status') is not None else payload.get('statusCode')
    normalized['statusText'] = payload.get('statusText') or payload.get('message')
    normalized['headers'] = payload.get('headers') if payload.get('headers') is not None else payload.get('header')
    normalized['data'] = (
        payload.get('data')
        if payload.get('data') is not None
        else payload.get('body') if payload.get('body') is not None
        else payload.get('result') if payload.get('result') is not None
        else payload.get('output')
    )
    return normalized


def _extract_http_node_io(full_response, agent_flow_data=None):
    """
    Extract input/output from HTTP node in agent flow (e.g., httpAgentflow).
    Returns dict with keys: input, output (or None if not found).
    """
    steps = []
    if isinstance(full_response, dict):
        steps = full_response.get('agentFlowExecutedData') or []
    if not steps and isinstance(agent_flow_data, list):
        steps = agent_flow_data

    debug = {
        'step_count': len(steps) if isinstance(steps, list) else 0,
        'step_names': [],
        'candidate_steps': [],
        'matched_step': None,
        'matched_by': None,
    }

    if not isinstance(steps, list):
        return {'input': None, 'output': None, 'debug': debug}

    for index, step in enumerate(steps, start=1):
        if not isinstance(step, dict):
            continue
        data = step.get('data') if isinstance(step.get('data'), dict) else {}
        name = (
            (data.get('name') or '')
            or (step.get('nodeLabel') or '')
            or (step.get('nodeName') or '')
            or (step.get('nodeId') or '')
        )
        name_lower = name.lower() if isinstance(name, str) else ''
        if name:
            debug['step_names'].append(name)

        input_val = data.get('input') or step.get('input') or step.get('nodeInput')
        output_val = data.get('output') or step.get('output') or step.get('nodeOutput')

        input_unwrapped = _unwrap_http_payload(input_val)
        output_unwrapped = _unwrap_http_payload(output_val)
        if isinstance(output_unwrapped, dict) and isinstance(output_unwrapped.get('response'), dict):
            output_unwrapped = output_unwrapped.get('response')

        input_candidate = _normalize_http_input(input_unwrapped) if isinstance(input_unwrapped, dict) else input_unwrapped
        output_candidate = _normalize_http_output(output_unwrapped) if isinstance(output_unwrapped, dict) else output_unwrapped

        name_match = 'http' in name_lower
        shape_match = (
            _looks_like_http_input(input_unwrapped)
            or _looks_like_http_output(output_unwrapped)
        )

        if name_match or shape_match:
            if len(debug['candidate_steps']) < 12:
                debug['candidate_steps'].append({
                    'index': index,
                    'name': name or f'Step {index}',
                    'name_match': name_match,
                    'shape_match': shape_match,
                    'input_keys': sorted(input_unwrapped.keys())[:20] if isinstance(input_unwrapped, dict) else [],
                    'output_keys': sorted(output_unwrapped.keys())[:20] if isinstance(output_unwrapped, dict) else [],
                })

            debug['matched_step'] = name or f'Step {index}'
            debug['matched_by'] = 'name' if name_match else 'shape'
            return {
                'input': input_candidate,
                'output': output_candidate,
                'debug': debug,
            }

    return {'input': None, 'output': None, 'debug': debug}


def _extract_http_node_output(full_response, agent_flow_data=None):
    """
    Backwards-compatible helper for output only.
    """
    http_io = _extract_http_node_io(full_response, agent_flow_data)
    if isinstance(http_io, dict):
        return http_io.get('output')
    return None


def _parse_nlp_input(input_text):
    """
    Parse natural language input into structured data.
    Extracts: intent, ten_san_pham, dung_luong, mau_sac, tinh_trang
    """
    import re
    
    if not input_text:
        return None
    
    parsed = {
        'intent': None,
        'ten_san_pham': None,
        'dung_luong': None,
        'mau_sac': None,
        'tinh_trang': None,
    }
    
    # Detect intent (both diacritic and non-diacritic)
    intent_patterns = {
        'hangton': r'hàng\s*tồn|hang\s*ton|hangton|tồn\s*kho|ton\s*kho|tonkho|còn\s*hàng|con\s*hang|conhang|stock|inventory',
        'gia': r'giá|gia|price|bao\s*nhiêu|bao\s*nhieu|chi\s*phí|chi\s*phi',
        'thongtin': r'thông\s*tin|thong\s*tin|thongtin|info|chi\s*tiết|chi\s*tiet|cấu\s*hình|cau\s*hinh|spec',
        'sosánh': r'so\s*sánh|so\s*sanh|sosanh|compare|khác\s*nhau|khac\s*nhau',
    }
    for intent, pattern in intent_patterns.items():
        if re.search(pattern, input_text, re.IGNORECASE):
            parsed['intent'] = intent
            break
    
    # Extract storage/capacity
    storage_match = re.search(r'(\d+)\s*(GB|TB)', input_text, re.IGNORECASE)
    if storage_match:
        parsed['dung_luong'] = f"{storage_match.group(1)}{storage_match.group(2).upper()}"
    
    # Extract color
    color_pattern = r'màu\s*(\S+)|đen|trắng|xanh|đỏ|vàng|tím|hồng|xám|bạc|gold|silver|black|white|blue|red|purple|pink|gray|grey'
    color_match = re.search(color_pattern, input_text, re.IGNORECASE)
    if color_match:
        parsed['mau_sac'] = color_match.group(1) if color_match.group(1) else color_match.group(0)
    
    # Extract condition
    condition_match = re.search(r'mới|cũ|99%|95%|90%|like new', input_text, re.IGNORECASE)
    if condition_match:
        parsed['tinh_trang'] = condition_match.group(0)
    
    # Extract product name - remove keywords, storage, color, condition
    product_name = input_text
    # Remove intent keywords (diacritic + non-diacritic)
    product_name = _INTENT_WORD_PATTERN.sub(' ', product_name)
    # Remove storage
    product_name = re.sub(r'\d+\s*(GB|TB)', '', product_name, flags=re.IGNORECASE)
    # Remove color keywords
    product_name = re.sub(r'màu\s*\S+', '', product_name, flags=re.IGNORECASE)
    # Remove condition
    product_name = re.sub(r'mới|cũ|99%|95%|90%|like new', '', product_name, flags=re.IGNORECASE)
    # Clean up
    product_name = re.sub(r'\s+', ' ', product_name).strip()
    
    if product_name:
        parsed['ten_san_pham'] = product_name
    
    return parsed


def _scoped_logs(request):
    """Log của đúng công ty đang đăng nhập (superuser thấy tất cả)."""
    return scope_queryset(FlowiseLog.objects.all(), request)


def _filter_logs(logs, params):
    """Áp bộ lọc từ query string. Trả về (queryset, giá trị đã chuẩn hoá)."""
    search_query = (params.get('q') or '').strip()
    zalo_id = (params.get('zalo_id') or '').strip()
    channel = (params.get('channel') or '').strip()
    errors_only = (params.get('errors_only') or '').strip() == '1'
    flag = (params.get('flag') or '').strip()
    date_from = parse_date((params.get('from') or '').strip())
    date_to = parse_date((params.get('to') or '').strip())

    if search_query:
        logs = logs.filter(
            Q(session_id__icontains=search_query) |
            Q(zalo_user_id__icontains=search_query) |
            Q(question__icontains=search_query) |
            Q(response_text__icontains=search_query)
        )
    if zalo_id:
        logs = logs.filter(
            Q(zalo_user_id__icontains=zalo_id) |
            Q(session_id__icontains=zalo_id)
        )
    if channel:
        logs = logs.filter(channel=channel)
    if errors_only:
        logs = logs.filter(is_error=True)
    if flag:
        logs = logs.filter(issue_flags__contains=[flag])
    if date_from:
        logs = logs.filter(created_at__date__gte=date_from)
    if date_to:
        logs = logs.filter(created_at__date__lte=date_to)

    return logs, {
        'search_query': search_query,
        'zalo_id': zalo_id,
        'channel': channel,
        'errors_only': errors_only,
        'flag': flag,
        'date_from': (params.get('from') or '').strip(),
        'date_to': (params.get('to') or '').strip(),
    }


@login_required
@company_required
@require_http_methods(["GET"])
def flowise_logs_list(request):
    """
    Hiển thị danh sách Flowise logs với tìm kiếm
    URL: /flowise-logs/
    """
    page_num = request.GET.get('page', 1)
    scoped = _scoped_logs(request)
    logs, filters = _filter_logs(scoped, request.GET)
    logs = logs.order_by('-created_at')


    # Paginate
    paginator = Paginator(logs, 20)
    page_obj = paginator.get_page(page_num)

    # Auto-fill/refresh analysis for logs missing summary/flags or new flags
    for log in page_obj.object_list:
        if not log.analysis_summary or log.issue_flags is None or 'count_zero' not in (log.issue_flags or []):
            issue_flags, summary = analyze_flowise_log(
                question=log.question,
                response_text=log.response_text,
                response_status=log.response_status,
                is_error=log.is_error,
                error_message=log.error_message,
                full_response=log.full_response,
            )
            if issue_flags != (log.issue_flags or []) or summary != (log.analysis_summary or ''):
                log.issue_flags = issue_flags
                log.analysis_summary = summary
                log.save(update_fields=['issue_flags', 'analysis_summary'])
    
    # Stats — luôn tính trên phạm vi công ty, không phải toàn hệ thống.
    total_logs = scoped.count()
    error_logs = scoped.filter(is_error=True).count()
    day_ago = timezone.now() - timedelta(hours=24)
    recent = scoped.filter(created_at__gte=day_ago)
    logs_today = recent.count()
    avg_response_ms = int(recent.aggregate(value=Avg('response_time_ms'))['value'] or 0)

    # Các cờ cảnh báo hay gặp trong 7 ngày — để lọc nhanh đúng loại lỗi.
    flag_counts = {}
    week_ago = timezone.now() - timedelta(days=7)
    for flags in scoped.filter(created_at__gte=week_ago).values_list('issue_flags', flat=True):
        for flag_name in flags or []:
            flag_counts[flag_name] = flag_counts.get(flag_name, 0) + 1
    top_flags = sorted(flag_counts.items(), key=lambda item: -item[1])[:8]


    # Group logs by zalo_user_id (fallback to session_id) within current page
    grouped_map = {}
    grouped_logs = []
    for log in page_obj.object_list:
        group_key = log.zalo_user_id or log.session_id or 'unknown'
        if group_key not in grouped_map:
            grouped_map[group_key] = {
                'key': group_key,
                'label': log.zalo_user_id or log.session_id or 'Unknown',
                'logs': [],
            }
            grouped_logs.append(grouped_map[group_key])
        grouped_map[group_key]['logs'].append(log)

    for group in grouped_logs:
        group['logs'] = sorted(group['logs'], key=lambda item: item.created_at, reverse=True)

    context = {
        'page_obj': page_obj,
        'grouped_logs': grouped_logs,
        'total_logs': total_logs,
        'error_logs': error_logs,
        'logs_today': logs_today,
        'avg_response_ms': avg_response_ms,
        'top_flags': top_flags,
        'export_query': request.GET.urlencode(),
        **filters,
    }

    return render(request, 'core/flowise_logs.html', context)


@login_required
@company_required
@require_http_methods(["GET"])
def flowise_logs_export(request):
    """Xuất CSV đúng tập log đang lọc."""
    logs, _ = _filter_logs(_scoped_logs(request), request.GET)

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="nhat-ky-hoi-thoai.csv"'
    response.write('﻿')  # BOM cho Excel

    writer = csv.writer(response)
    writer.writerow([
        'Thời điểm', 'Kênh', 'Session', 'Câu hỏi', 'Phản hồi', 'Trạng thái HTTP',
        'Lỗi', 'Thời gian (ms)', 'Model', 'Cờ cảnh báo', 'Tóm tắt',
    ])
    for log in logs.order_by('-created_at')[:5000]:
        writer.writerow([
            log.created_at.strftime('%d/%m/%Y %H:%M:%S'),
            log.channel,
            log.session_id,
            (log.question or '').replace('\n', ' '),
            (log.response_text or '').replace('\n', ' '),
            log.response_status,
            (log.error_message or '').replace('\n', ' '),
            log.response_time_ms,
            log.model_name,
            ', '.join(log.issue_flags or []),
            (log.analysis_summary or '').replace('\n', ' '),
        ])
    return response


_AGENT_LABELS = {
    'agentAgentflow_0': 'Agent Dịch Vụ',
    'agentAgentflow_1': 'Agent Tư Vấn',
    'llmAgentflow_0': 'LLM Ngoài Luồng',
}

_AGENT_INTENT_MAP = {
    'agentAgentflow_0': 'DICH_VU',
    'agentAgentflow_1': 'TU_VAN',
    'llmAgentflow_0': 'NGOAI_LUONG',
}


def _extract_agent_flow_info(full_response, agent_flow_data=None):
    """
    Extract multi-agent flow information from agentFlowExecutedData:
    - Intent classification (from conditionAgentAgentflow)
    - Customer context (from customFunctionAgentflow_0 output)
    - Which agent handled the request
    """
    info = {
        'intent': None,
        'intent_raw': None,
        'customer_name': None,
        'customer_phone': None,
        'is_new_customer': True,
        'customer_info_line': None,
        'active_agent_id': None,
        'active_agent_label': None,
        'newer': None,
        'history_chat': None,
        'found': False,
    }

    steps = []
    if isinstance(full_response, dict):
        steps = full_response.get('agentFlowExecutedData') or []
    if not steps and isinstance(agent_flow_data, list):
        steps = agent_flow_data

    if not isinstance(steps, list):
        return info

    for step in steps:
        if not isinstance(step, dict):
            continue

        data = step.get('data') if isinstance(step.get('data'), dict) else {}
        node_id = step.get('nodeId') or data.get('id') or ''
        output = data.get('output') if isinstance(data.get('output'), dict) else {}
        output_content = output.get('content') or ''
        if not isinstance(output_content, str):
            output_content = str(output_content) if output_content else ''

        # --- Condition Agent → intent classification ---
        if 'conditionAgent' in node_id:
            intent_text = output_content.strip()
            # Handle JSON output like {"output": "DICH_VU"}
            if intent_text.startswith('{'):
                try:
                    parsed = json.loads(intent_text)
                    if isinstance(parsed, dict) and 'output' in parsed:
                        intent_text = parsed['output']
                except (json.JSONDecodeError, ValueError):
                    pass
            info['intent_raw'] = output_content.strip()
            if intent_text in ('DICH_VU', 'TU_VAN', 'NGOAI_LUONG'):
                info['intent'] = intent_text
            elif intent_text:
                info['intent'] = intent_text

        # --- Custom Function 0 → customer context + history ---
        if node_id == 'customFunctionAgentflow_0':
            cf_output = output_content
            if 'customer_info:' in cf_output or 'newer:' in cf_output:
                info['found'] = True
                for line in cf_output.split('\n'):
                    line = line.strip()
                    if line.startswith('customer_info:'):
                        ci = line[len('customer_info:'):].strip()
                        info['customer_info_line'] = ci
                        if 'Khách hàng mới' in ci:
                            info['is_new_customer'] = True
                        else:
                            info['is_new_customer'] = False
                            for part in ci.split('|'):
                                part = part.strip()
                                if part.startswith('Tên:'):
                                    info['customer_name'] = part[4:].strip()
                                elif part.startswith('SDT:'):
                                    info['customer_phone'] = part[4:].strip()
                    elif line.startswith('newer:'):
                        info['newer'] = line[len('newer:'):].strip()

                # Extract history block
                if 'history_human_chat:' in cf_output:
                    parts = cf_output.split('history_human_chat:')
                    if len(parts) > 1:
                        history_block = parts[1].split('newer:')[0].strip()
                        if history_block and history_block != '(không có)':
                            info['history_chat'] = history_block

        # --- Agent nodes → which agent handled ---
        if node_id in _AGENT_LABELS:
            info['active_agent_id'] = node_id
            info['active_agent_label'] = _AGENT_LABELS[node_id]
            info['found'] = True
            # Infer intent from agent if condition agent didn't set it
            if not info['intent'] and node_id in _AGENT_INTENT_MAP:
                info['intent'] = _AGENT_INTENT_MAP[node_id]

    return info


@login_required
@company_required
@require_http_methods(["GET"])
def flowise_log_detail(request, log_id):
    """
    Xem chi tiết một Flowise log
    URL: /flowise-logs/<log_id>/
    """
    log = get_object_or_404(FlowiseLog, id=log_id)
    if not assert_company_object(log, request):
        raise Http404('Log không thuộc công ty của bạn.')

    # Auto-fill/refresh analysis for detail view
    if not log.analysis_summary or log.issue_flags is None or 'count_zero' not in (log.issue_flags or []):
        issue_flags, summary = analyze_flowise_log(
            question=log.question,
            response_text=log.response_text,
            response_status=log.response_status,
            is_error=log.is_error,
            error_message=log.error_message,
            full_response=log.full_response,
        )
        if issue_flags != (log.issue_flags or []) or summary != (log.analysis_summary or ''):
            log.issue_flags = issue_flags
            log.analysis_summary = summary
            log.save(update_fields=['issue_flags', 'analysis_summary'])

    # Serialize full_response safely for inline JS usage
    try:
        full_response_json = json.dumps(
            log.full_response or {},
            cls=DjangoJSONEncoder
        ).replace('</', '<\\/')
    except Exception:
        full_response_json = '{}'

    # Extract tool calls (name/input/output) for easy debugging
    raw_tools = _collect_used_tools(log.full_response or {})
    tool_calls = []
    for tool in raw_tools:
        name = tool.get('tool') or tool.get('name') or ''
        tool_input = tool.get('toolInput') or tool.get('input') or ''
        if isinstance(tool_input, dict):
            tool_input = tool_input.get('input') or _format_tool_value(tool_input)
        tool_output = tool.get('toolOutput') or tool.get('output') or ''
        tool_calls.append({
            'name': name,
            'input': _format_tool_value(tool_input),
            'output': _format_tool_value(tool_output),
        })

    # Normalize agent flow steps to avoid template lookup errors
    raw_steps = log.agent_flow_data if isinstance(log.agent_flow_data, list) else []
    agent_flow_steps = []
    for step in raw_steps:
        if not isinstance(step, dict):
            agent_flow_steps.append({
                'name': 'Node',
                'type': 'Unknown',
                'input': step,
                'output': None,
            })
            continue

        data = step.get('data')
        if not isinstance(data, dict):
            data = {}

        name = (
            step.get('nodeName')
            or step.get('name')
            or step.get('nodeLabel')
            or data.get('name')
            or data.get('id')
            or step.get('nodeId')
            or 'Node'
        )
        step_type = (
            step.get('nodeType')
            or step.get('type')
            or data.get('type')
            or step.get('status')
            or 'Unknown'
        )

        input_val = step.get('input')
        if input_val is None:
            input_val = step.get('nodeInput')
        if input_val is None:
            input_val = data.get('input')

        output_val = step.get('output')
        if output_val is None:
            output_val = step.get('nodeOutput')
        if output_val is None:
            output_val = data.get('output')

        agent_flow_steps.append({
            'name': name,
            'type': step_type,
            'input': input_val,
            'output': output_val,
        })

    # Normalize source documents to avoid template lookup errors
    raw_docs = log.source_documents if isinstance(log.source_documents, list) else []
    source_documents = []
    for doc in raw_docs:
        if isinstance(doc, dict):
            content = (
                doc.get('pageContent')
                or doc.get('page_content')
                or doc.get('content')
                or doc.get('text')
                or ''
            )
            if not content and doc:
                try:
                    content = json.dumps(doc, ensure_ascii=False)
                except Exception:
                    content = str(doc)
            metadata = doc.get('metadata')
        else:
            content = str(doc) if doc is not None else ''
            metadata = None

        source_documents.append({
            'content': content,
            'metadata': metadata,
        })
    
    # Extract sql_sum specific details for NLP visualization
    sql_sum_details = _extract_sql_sum_details(log.full_response, log.agent_flow_data)
    http_node_io = _extract_http_node_io(log.full_response, log.agent_flow_data)
    http_node_input = http_node_io.get('input') if isinstance(http_node_io, dict) else None
    http_node_output = http_node_io.get('output') if isinstance(http_node_io, dict) else None
    http_node_debug = http_node_io.get('debug') if isinstance(http_node_io, dict) else None
    price_reference_compare = None
    if sql_sum_details.get('parsed_input'):
        ten_san_pham = sql_sum_details['parsed_input'].get('ten_san_pham')
        if ten_san_pham:
            parsed_color = sql_sum_details['parsed_input'].get('mau_sac')
            parsed_rom = sql_sum_details['parsed_input'].get('dung_luong')
            price_reference_compare = _compare_price_reference(
                ten_san_pham, color=parsed_color, rom=parsed_rom
            )
    
    # Extract multi-agent flow info (intent, customer, active agent)
    agent_flow_info = _extract_agent_flow_info(log.full_response, log.agent_flow_data)

    context = {
        'log': log,
        'full_response_json': full_response_json,
        'agent_flow_steps': agent_flow_steps,
        'source_documents': source_documents,
        'analysis_summary': log.analysis_summary,
        'issue_flags': log.issue_flags or [],
        'tool_calls': tool_calls,
        'sql_sum_details': sql_sum_details,
        'price_reference_compare': price_reference_compare,
        'http_node_input': http_node_input,
        'http_node_output': http_node_output,
        'http_node_debug': http_node_debug,
        'agent_flow_info': agent_flow_info,
    }
    
    return render(request, 'core/flowise_log_detail.html', context)


@login_required
@company_required
@require_http_methods(["POST"])
def flowise_log_replay(request, log_id):
    """
    Replay a Flowise call from the log detail page (server-side to avoid mixed content).
    """
    denied = require_manage_company(request)
    if denied:
        return denied

    log = get_object_or_404(FlowiseLog, id=log_id)
    if not assert_company_object(log, request):
        raise Http404('Log không thuộc công ty của bạn.')

    try:
        payload = json.loads(request.body) if request.body else {}
    except Exception:
        payload = {}

    question = str(payload.get('question') or log.question or '').strip()[:50_000]
    if not question:
        return JsonResponse({'ok': False, 'error': 'Câu hỏi replay đang trống.'}, status=400)

    outbound = {
        'question': question,
        # Không chuyển tiếp overrideConfig tuỳ ý từ trình duyệt. Flowise có thể
        # cho phép override biến/node; replay chỉ cần giữ đúng session gốc.
        'overrideConfig': {'sessionId': log.session_id},
    }

    company_config = get_company_flowise_config(log.company)
    if company_config:
        flowise_url = build_flowise_prediction_url(
            company_config.get('api_base') or getattr(settings, 'FLOWISE_API_BASE', ''),
            company_config.get('flow_id') or getattr(settings, 'FLOWISE_FLOW_ID', ''),
        )
    else:
        flowise_url = str(getattr(settings, 'FLOWISE_REPLAY_URL', '') or '').strip()
        if not flowise_url:
            flowise_url = build_flowise_prediction_url(
                getattr(settings, 'FLOWISE_API_BASE', ''),
                getattr(settings, 'FLOWISE_FLOW_ID', ''),
            )
    if not flowise_url:
        return JsonResponse({
            'ok': False,
            'error': 'Missing Flowise replay URL configuration',
        }, status=500)

    allowed_hosts = (
        company_config.get('allowed_hosts')
        if company_config.get('allowed_hosts') is not None
        else getattr(settings, 'FLOWISE_ALLOWED_HOSTS', [])
    )
    allow_private_hosts = company_config.get('allow_private_hosts')
    if allow_private_hosts is None:
        allow_private_hosts = bool(getattr(settings, 'FLOWISE_ALLOW_PRIVATE_HOSTS', False))
    ok_url, reason = validate_outbound_url(
        flowise_url,
        allowed_schemes=('https', 'http') if settings.DEBUG else ('https',),
        allowed_hosts=allowed_hosts,
        allow_private_hosts=bool(allow_private_hosts),
    )
    if not ok_url:
        return JsonResponse(
            {'ok': False, 'error': f'Flowise replay URL bị chặn: {reason}'},
            status=400,
        )

    headers = {
        'Content-Type': 'application/json',
        'Accept': 'application/json',
    }
    api_token = company_config.get('api_token') or getattr(settings, 'FLOWISE_API_TOKEN', '')
    if api_token:
        headers['Authorization'] = f'Bearer {api_token}'

    try:
        timeout = company_config.get('request_timeout')
        if timeout is None:
            timeout = getattr(settings, 'FLOWISE_REQUEST_TIMEOUT', 30)
        resp = requests.post(
            flowise_url,
            json=outbound,
            headers=headers,
            timeout=timeout,
            allow_redirects=False,
        )
        try:
            data = resp.json()
        except ValueError:
            data = resp.text

        return JsonResponse({
            'ok': resp.ok,
            'status': resp.status_code,
            'data': data,
        }, status=resp.status_code if resp.status_code else 200)
    except requests.RequestException:
        logger.exception('Flowise replay request failed log_id=%s', log.id)
        return JsonResponse({
            'ok': False,
            'error': 'Không kết nối được Flowise. Vui lòng thử lại sau.',
        }, status=502)


@login_required
@company_required
@require_http_methods(["GET"])
def api_flowise_logs(request):
    """
    API endpoint để lấy Flowise logs
    GET /api_dashboard/flowise-logs/
    """
    search_query = request.GET.get('q', '').strip()
    zalo_id = request.GET.get('zalo_id', '').strip()
    limit = max(1, min(int(request.GET.get('limit', 50) or 50), 200))

    logs = _scoped_logs(request)
    
    if search_query:
        logs = logs.filter(
            Q(session_id__icontains=search_query) |
            Q(zalo_user_id__icontains=search_query) |
            Q(question__icontains=search_query)
        )
    
    if zalo_id:
        logs = logs.filter(
            Q(zalo_user_id__icontains=zalo_id) |
            Q(session_id__icontains=zalo_id)
        )
    
    logs = logs[:limit]
    
    logs_data = []
    for log in logs:
        logs_data.append({
            'id': str(log.id),
            'session_id': log.session_id,
            'zalo_user_id': log.zalo_user_id,
            'channel': log.channel,
            'question_preview': log.get_question_preview(),
            'response_preview': log.get_response_preview(),
            'response_status': log.response_status,
            'response_time_ms': log.response_time_ms,
            'is_error': log.is_error,
            'analysis_summary': log.analysis_summary,
            'issue_flags': log.issue_flags or [],
            'created_at': log.created_at.isoformat(),
        })
    
    return JsonResponse({
        'ok': True,
        'logs': logs_data,
        'count': len(logs_data),
    })


@login_required
@company_required
@require_http_methods(["GET"])
def api_flowise_log_detail(request, log_id):
    """
    API endpoint để lấy chi tiết một Flowise log
    GET /api_dashboard/flowise-logs/<log_id>/
    """
    log = _scoped_logs(request).filter(id=log_id).first()
    if log is None:
        return JsonResponse({'ok': False, 'error': 'Log not found'}, status=404)
    
    return JsonResponse({
        'ok': True,
        'log': {
            'id': str(log.id),
            'session_id': log.session_id,
            'zalo_user_id': log.zalo_user_id,
            'channel': log.channel,
            'question': log.question,
            'response_text': log.response_text,
            'response_status': log.response_status,
            'response_keys': log.response_keys,
            'source_documents': log.source_documents,
            'sql_query': log.sql_query,
            'sql_result': log.sql_result,
            'agent_flow_data': log.agent_flow_data,
            'agent_reasoning': log.agent_reasoning,
            'chat_history_count': log.chat_history_count,
            'token_usage': log.token_usage,
            'full_response': log.full_response,
            'is_error': log.is_error,
            'error_message': log.error_message,
            'response_time_ms': log.response_time_ms,
            'analysis_summary': log.analysis_summary,
            'issue_flags': log.issue_flags or [],
            'created_at': log.created_at.isoformat(),
        }
    })
