"""
Kho tri thức (``/knowledge/``) — quản lý nguồn dữ liệu mà bot dùng để trả lời.

Trang này trước đây chỉ liệt kê tài liệu; giờ là nơi làm việc thật: thêm nguồn
(tệp / link Google / ghi chú gõ tay), xử lý lại nguồn lỗi, bật tắt, xem nội dung
đã trích xuất và thử truy xuất bằng một câu hỏi.

Việc trích xuất chạy **đồng bộ** ngay trong request, giống đường upload cũ, vì
nguồn tri thức thường nhỏ và người dùng cần biết ngay tài liệu có đọc được
không. Nếu sau này có tệp lớn thì chuyển ``process_bot_document`` sang Celery —
mọi chỗ gọi đều đã đi qua một hàm duy nhất.
"""
import csv
import json

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET, require_POST

from .bot_context import _chunks, _tokens, process_bot_document
from .company_scope import (
    can_manage_company,
    request_scope,
    require_manage_company,
    scope_queryset,
    workspace_required,
)
from .intent_studio import get_pack
from .models import BotConfig, BotDocument

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
ALLOWED_UPLOAD_SUFFIXES = {'pdf', 'docx', 'xlsx', 'xlsm', 'txt', 'md', 'csv'}
STATUS_LABELS = {'ready': 'Sẵn sàng', 'pending': 'Đang xử lý', 'failed': 'Lỗi'}


def _json_body(request):
    try:
        return json.loads(request.body or '{}')
    except (TypeError, ValueError):
        return None


def _documents(request):
    return scope_queryset(BotDocument.objects.select_related('bot_config'), request)


def _get_document(request, document_id):
    return get_object_or_404(_documents(request), pk=document_id)


def _process_document(document):
    """Chọn xử lý nền ở production, giữ chế độ đồng bộ cho dev/test."""
    if not getattr(settings, 'BOT_DOCUMENT_ASYNC', False):
        return process_bot_document(document)

    document.processing_status = 'pending'
    document.processing_error = ''
    document.save(update_fields=['processing_status', 'processing_error', 'updated_at'])

    from .tasks import enqueue_bot_document_processing

    transaction.on_commit(
        lambda: enqueue_bot_document_processing(str(document.id)),
        robust=True,
    )
    return document


def _detect_type(file_link, uploaded_file):
    if file_link:
        if 'docs.google.com/spreadsheets' in file_link:
            return 'google_sheet'
        if 'docs.google.com/document' in file_link:
            return 'google_doc'
        return 'file'
    if uploaded_file:
        suffix = uploaded_file.name.rsplit('.', 1)[-1].lower() if '.' in uploaded_file.name else ''
        return 'image' if suffix in {'jpg', 'jpeg', 'png', 'gif', 'webp'} else 'file'
    return 'text'


def serialize_document(document, *, with_text=False):
    data = {
        'id': str(document.id),
        'name': document.name,
        'type': document.type,
        'type_label': document.get_type_display(),
        'description': document.description,
        'status': document.processing_status,
        'status_label': STATUS_LABELS.get(document.processing_status, document.processing_status),
        'error': document.processing_error,
        'is_active': document.is_active,
        'bot_name': document.bot_config.name if document.bot_config else 'Dùng chung',
        'bot_id': str(document.bot_config_id) if document.bot_config_id else '',
        'url': document.get_file_url() or '',
        'char_count': len(document.extracted_text or ''),
        'updated_at': document.updated_at.isoformat() if document.updated_at else '',
    }
    if with_text:
        data['extracted_text'] = document.extracted_text or ''
    return data


@login_required
@workspace_required
def knowledge_hub(request):
    company, _ = request_scope(request)
    documents = _documents(request)

    search = (request.GET.get('q') or '').strip()
    status = (request.GET.get('status') or '').strip()
    doc_type = (request.GET.get('type') or '').strip()
    bot_id = (request.GET.get('bot') or '').strip()

    filtered = documents
    if search:
        filtered = filtered.filter(
            Q(name__icontains=search)
            | Q(description__icontains=search)
            | Q(extracted_text__icontains=search)
        )
    if status in STATUS_LABELS:
        filtered = filtered.filter(processing_status=status)
    if doc_type in dict(BotDocument.TYPE_CHOICES):
        filtered = filtered.filter(type=doc_type)
    if bot_id:
        filtered = filtered.filter(bot_config_id=bot_id)

    page_obj = Paginator(filtered.order_by('-updated_at'), 20).get_page(request.GET.get('page', 1))
    pack = get_pack(getattr(company, 'industry', '') or '') if company else None

    context = {
        'page_obj': page_obj,
        'documents': [serialize_document(doc) for doc in page_obj.object_list],
        'can_manage': can_manage_company(request.user, company),
        'company': company,
        'search': search,
        'status': status,
        'doc_type': doc_type,
        'bot_id': bot_id,
        'type_choices': BotDocument.TYPE_CHOICES,
        'status_choices': list(STATUS_LABELS.items()),
        'bots': scope_queryset(BotConfig.objects.all(), request).order_by('name'),
        'total': documents.count(),
        'ready': documents.filter(processing_status='ready').count(),
        'failed': documents.filter(processing_status='failed').count(),
        'inactive': documents.filter(is_active=False).count(),
        'total_chars': sum(len(t or '') for t in documents.values_list('extracted_text', flat=True)),
        # Gợi ý theo lĩnh vực: nói thẳng nên nạp tài liệu gì thay vì để trang trống.
        'knowledge_prompts': (pack.get('knowledge_prompts') or []) if pack else [],
    }
    return render(request, 'core/knowledge_hub.html', context)


@login_required
@workspace_required
@require_POST
def api_knowledge_create(request):
    """Thêm nguồn: tệp tải lên, link Google, hoặc ghi chú gõ tay."""
    denied = require_manage_company(request)
    if denied:
        return denied

    company, _ = request_scope(request)
    if company is None:
        return JsonResponse({'ok': False, 'error': 'Superuser cần chọn công ty cụ thể.'}, status=400)

    name = (request.POST.get('name') or '').strip()
    description = (request.POST.get('description') or '').strip()
    file_link = (request.POST.get('file_link') or '').strip()
    raw_text = (request.POST.get('text') or '').strip()
    bot_id = (request.POST.get('bot_id') or '').strip()
    uploaded_file = request.FILES.get('file')

    if not uploaded_file and not file_link and not raw_text:
        return JsonResponse(
            {'ok': False, 'error': 'Cần tải tệp lên, dán link Google, hoặc nhập nội dung.'}, status=400
        )

    if uploaded_file:
        if uploaded_file.size > MAX_UPLOAD_BYTES:
            return JsonResponse({'ok': False, 'error': 'Tệp vượt quá 10 MB.'}, status=400)
        suffix = uploaded_file.name.rsplit('.', 1)[-1].lower() if '.' in uploaded_file.name else ''
        if suffix not in ALLOWED_UPLOAD_SUFFIXES:
            allowed = ', '.join(sorted(ALLOWED_UPLOAD_SUFFIXES))
            return JsonResponse(
                {'ok': False, 'error': f'Chưa hỗ trợ định dạng .{suffix}. Định dạng đọc được: {allowed}.'},
                status=400,
            )

    bot_config = None
    if bot_id:
        bot_config = scope_queryset(BotConfig.objects.all(), request).filter(pk=bot_id).first()
        if bot_config is None:
            return JsonResponse({'ok': False, 'error': 'Bot không tồn tại trong công ty này.'}, status=404)
    else:
        bot_config = scope_queryset(BotConfig.objects.filter(is_active=True), request).first()

    doc_type = 'text' if raw_text and not uploaded_file and not file_link else _detect_type(file_link, uploaded_file)
    default_name = uploaded_file.name if uploaded_file else (file_link or 'Ghi chú tri thức')

    document = BotDocument.objects.create(
        company=company,
        bot_config=bot_config,
        name=(name or default_name)[:255],
        description=description,
        file=uploaded_file,
        file_link=file_link,
        type=doc_type,
        extracted_text=raw_text if doc_type == 'text' else '',
        is_active=True,
    )
    _process_document(document)

    status = document.processing_status
    if status == 'ready':
        message = 'Đã thêm và xử lý nguồn tri thức.'
    elif status == 'pending':
        message = 'Đã thêm nguồn. Hệ thống đang xử lý trong nền.'
    else:
        message = f'Đã lưu nhưng chưa đọc được nội dung: {document.processing_error}'
    return JsonResponse({
        'ok': True,
        'document': serialize_document(document),
        'message': message,
    }, json_dumps_params={'ensure_ascii': False})


@login_required
@workspace_required
@require_POST
def api_knowledge_update(request, document_id):
    denied = require_manage_company(request)
    if denied:
        return denied

    document = _get_document(request, document_id)
    data = _json_body(request)
    if data is None:
        return JsonResponse({'ok': False, 'error': 'Dữ liệu JSON không hợp lệ.'}, status=400)

    fields = []
    if 'name' in data:
        name = str(data.get('name') or '').strip()[:255]
        if not name:
            return JsonResponse({'ok': False, 'error': 'Tên nguồn không được để trống.'}, status=400)
        document.name = name
        fields.append('name')
    if 'description' in data:
        document.description = str(data.get('description') or '')
        fields.append('description')
    if 'is_active' in data:
        document.is_active = bool(data.get('is_active'))
        fields.append('is_active')
    if 'bot_id' in data:
        bot_id = str(data.get('bot_id') or '').strip()
        if bot_id:
            bot = scope_queryset(BotConfig.objects.all(), request).filter(pk=bot_id).first()
            if bot is None:
                return JsonResponse({'ok': False, 'error': 'Bot không tồn tại.'}, status=404)
            document.bot_config = bot
        else:
            document.bot_config = None
        fields.append('bot_config')

    reprocess = False
    if 'text' in data and document.type == 'text':
        document.extracted_text = str(data.get('text') or '').strip()
        fields.append('extracted_text')
        reprocess = True

    if not fields:
        return JsonResponse({'ok': False, 'error': 'Không có gì để cập nhật.'}, status=400)

    fields.append('updated_at')
    document.save(update_fields=fields)
    if reprocess:
        _process_document(document)

    return JsonResponse({
        'ok': True, 'document': serialize_document(document), 'message': 'Đã lưu thay đổi.',
    }, json_dumps_params={'ensure_ascii': False})


@login_required
@workspace_required
@require_POST
def api_knowledge_reprocess(request, document_id):
    """Đọc lại nguồn — dùng khi Google Sheet đã cập nhật hoặc lần xử lý trước lỗi."""
    denied = require_manage_company(request)
    if denied:
        return denied

    document = _get_document(request, document_id)
    _process_document(document)
    status = document.processing_status
    if status == 'ready':
        message = f'Đã đọc lại, thu được {len(document.extracted_text)} ký tự.'
    elif status == 'pending':
        message = 'Đã xếp nguồn vào hàng đợi xử lý.'
    else:
        message = f'Vẫn chưa đọc được: {document.processing_error}'
    return JsonResponse({
        'ok': True,
        'document': serialize_document(document),
        'message': message,
    }, json_dumps_params={'ensure_ascii': False})


@login_required
@workspace_required
@require_POST
def api_knowledge_delete(request, document_id):
    denied = require_manage_company(request)
    if denied:
        return denied

    document = _get_document(request, document_id)
    name = document.name
    document.delete()
    return JsonResponse({'ok': True, 'message': f'Đã xoá “{name}”.'},
                        json_dumps_params={'ensure_ascii': False})


@login_required
@workspace_required
@require_GET
def api_knowledge_detail(request, document_id):
    document = _get_document(request, document_id)
    return JsonResponse(
        {'ok': True, 'document': serialize_document(document, with_text=True)},
        json_dumps_params={'ensure_ascii': False},
    )


@login_required
@workspace_required
@require_POST
def api_knowledge_search(request):
    """
    Thử truy xuất: nhập câu hỏi, xem đoạn tri thức nào được chọn và điểm khớp.

    Dùng đúng hàm chấm điểm của ``build_bot_instructions`` nên kết quả ở đây
    phản ánh thứ bot thật sẽ đọc, không phải một phép tìm kiếm khác.
    """
    data = _json_body(request) or {}
    question = str(data.get('question') or '').strip()
    if not question:
        return JsonResponse({'ok': False, 'error': 'Nhập câu hỏi để thử.'}, status=400)

    query_tokens = _tokens(question)
    hits = []
    documents = _documents(request).filter(is_active=True, processing_status='ready').exclude(extracted_text='')
    for document in documents:
        for index, chunk in enumerate(_chunks(document.extracted_text)):
            overlap = len(query_tokens & _tokens(chunk))
            if overlap:
                hits.append({
                    'document': document.name,
                    'document_id': str(document.id),
                    'chunk_index': index,
                    'score': overlap,
                    'excerpt': chunk[:400],
                })
    hits.sort(key=lambda item: (-item['score'], item['chunk_index']))

    return JsonResponse({
        'ok': True,
        'question': question,
        'hits': hits[:5],
        'searched_documents': documents.count(),
    }, json_dumps_params={'ensure_ascii': False})


@login_required
@workspace_required
@require_GET
def knowledge_export_csv(request):
    """Xuất danh mục nguồn để rà soát ngoài hệ thống."""
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="kho-tri-thuc.csv"'
    response.write('﻿')  # BOM để Excel đọc đúng tiếng Việt

    writer = csv.writer(response)
    writer.writerow(['Tên nguồn', 'Loại', 'Bot', 'Trạng thái', 'Đang bật', 'Số ký tự', 'Lỗi', 'Cập nhật'])
    for document in _documents(request).order_by('-updated_at'):
        writer.writerow([
            document.name,
            document.get_type_display(),
            document.bot_config.name if document.bot_config else 'Dùng chung',
            STATUS_LABELS.get(document.processing_status, document.processing_status),
            'Có' if document.is_active else 'Không',
            len(document.extracted_text or ''),
            document.processing_error,
            document.updated_at.strftime('%d/%m/%Y %H:%M') if document.updated_at else '',
        ])
    return response
