"""
Django management command xuất dữ liệu KPI ra file Excel.
Xuất 4 sheet chứa dữ liệu thô phục vụ tính toán 15 KPI AI Sale Operator.

Usage:
    python manage.py export_kpi_data                      # 30 ngày gần nhất
    python manage.py export_kpi_data --days 7              # 7 ngày
    python manage.py export_kpi_data --days 90             # 90 ngày
    python manage.py export_kpi_data --output /tmp/kpi.xlsx
"""
import os
from datetime import timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.utils import timezone

try:
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    HAS_OPENPYXL = True
except ImportError:
    HAS_OPENPYXL = False


class Command(BaseCommand):
    help = 'Xuất dữ liệu KPI ra file Excel (4 sheet: conversations, leads, flowise_logs, kpi_events)'

    def add_arguments(self, parser):
        parser.add_argument(
            '--days',
            type=int,
            default=30,
            help='Số ngày dữ liệu cần xuất (mặc định: 30)',
        )
        parser.add_argument(
            '--output',
            type=str,
            default='',
            help='Đường dẫn file output (mặc định: kpi_export_YYYYMMDD.xlsx)',
        )

    def handle(self, *args, **options):
        if not HAS_OPENPYXL:
            self.stderr.write(self.style.ERROR(
                'Cần cài openpyxl: pip install openpyxl'
            ))
            return

        days = options['days']
        now = timezone.now()
        window_end = now
        window_start = now - timedelta(days=days)

        output_path = options['output'] or f'kpi_export_{now.strftime("%Y%m%d_%H%M")}.xlsx'

        self.stdout.write(self.style.WARNING(
            f'Xuất KPI data: {days} ngày ({window_start.strftime("%d/%m/%Y")} → {window_end.strftime("%d/%m/%Y")})'
        ))

        # Import models — từng cái riêng, fallback None nếu chưa có trên server
        def _try_import(module_paths, name):
            """Import một class từ danh sách module paths, trả về None nếu không tìm thấy."""
            for mod_path in module_paths:
                try:
                    mod = __import__(mod_path, fromlist=[name])
                    return getattr(mod, name)
                except (ImportError, ModuleNotFoundError, AttributeError):
                    continue
            return None

        _model_paths = ['chatdash.core.models', 'core.models']
        _sales_paths = ['chatdash.core.sales_models', 'core.sales_models']

        Conversation = _try_import(_model_paths, 'Conversation')
        Message = _try_import(_model_paths, 'Message')
        Customer = _try_import(_model_paths, 'Customer')
        ConversationKPIEvent = _try_import(_model_paths, 'ConversationKPIEvent')
        FlowiseLog = _try_import(_model_paths, 'FlowiseLog')
        SalesLead = _try_import(_sales_paths, 'SalesLead')

        if not Conversation or not Message:
            self.stderr.write(self.style.ERROR(
                'Không tìm được model Conversation / Message. Kiểm tra lại code.'
            ))
            return

        missing = []
        if not ConversationKPIEvent:
            missing.append('ConversationKPIEvent')
        if not FlowiseLog:
            missing.append('FlowiseLog')
        if not SalesLead:
            missing.append('SalesLead')
        if missing:
            self.stdout.write(self.style.WARNING(
                f'  ⚠ Không tìm thấy: {", ".join(missing)} — sẽ bỏ qua sheet tương ứng.'
            ))

        wb = openpyxl.Workbook()

        # ── Style helpers ──
        header_font = Font(bold=True, size=11, color='FFFFFF')
        header_fill = PatternFill(start_color='4F46E5', end_color='4F46E5', fill_type='solid')
        header_align = Alignment(horizontal='center', vertical='center', wrap_text=True)
        thin_border = Border(
            bottom=Side(style='thin', color='E2E8F0'),
        )
        date_fmt = 'DD/MM/YYYY HH:MM'

        def style_header(ws, col_count):
            for col_idx in range(1, col_count + 1):
                cell = ws.cell(row=1, column=col_idx)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = header_align

        def auto_width(ws):
            for col_cells in ws.columns:
                max_len = 0
                col_letter = get_column_letter(col_cells[0].column)
                for cell in col_cells[:100]:
                    try:
                        cell_len = len(str(cell.value or ''))
                        if cell_len > max_len:
                            max_len = cell_len
                    except Exception:
                        pass
                ws.column_dimensions[col_letter].width = min(max(max_len + 3, 10), 45)

        def safe_str(val, max_len=500):
            if val is None:
                return ''
            s = str(val)
            return s[:max_len] if len(s) > max_len else s

        def safe_dt(dt_val):
            if dt_val is None:
                return ''
            try:
                local = timezone.localtime(dt_val)
                return local.replace(tzinfo=None)
            except Exception:
                if hasattr(dt_val, 'replace'):
                    return dt_val.replace(tzinfo=None)
                return dt_val

        # ════════════════════════════════════════════
        # SHEET 1: CONVERSATIONS
        # ════════════════════════════════════════════
        self.stdout.write('  [1/4] Xuất conversations...')
        ws1 = wb.active
        ws1.title = 'conversations'

        conv_headers = [
            'id', 'session_id', 'channel', 'mode', 'status',
            'created_at', 'last_message_at',
            'escalated_to_human_at', 'escalation_reason', 'escalation_source',
            'customer_name', 'customer_phone', 'customer_needs',
            'phone_collected_at', 'need_collected_at', 'full_db_at',
            'sales_qualified_at', 'preferred_store',
            'msg_count',
        ]
        ws1.append(conv_headers)
        style_header(ws1, len(conv_headers))

        conversations = Conversation.objects.filter(
            created_at__gte=window_start,
            created_at__lte=window_end,
        ).select_related('customer_profile').order_by('-created_at')

        conv_count = 0
        for conv in conversations.iterator(chunk_size=500):
            cp = None
            try:
                cp = conv.customer_profile
            except Customer.DoesNotExist:
                pass

            msg_count = Message.objects.filter(session_id=conv.session_id).count()

            ws1.append([
                str(conv.id),
                getattr(conv, 'session_id', '') or '',
                getattr(conv, 'channel', '') or '',
                getattr(conv, 'mode', '') or '',
                getattr(conv, 'status', '') or '',
                safe_dt(getattr(conv, 'created_at', None)),
                safe_dt(getattr(conv, 'last_message_at', None)),
                safe_dt(getattr(conv, 'escalated_to_human_at', None)),
                safe_str(getattr(conv, 'escalation_reason', '')),
                safe_str(getattr(conv, 'escalation_source', '')),
                safe_str(getattr(cp, 'name', '') if cp else ''),
                safe_str(getattr(cp, 'phone', '') if cp else ''),
                safe_str(getattr(cp, 'needs_latest', '') if cp else ''),
                safe_dt(getattr(cp, 'phone_collected_at', None) if cp else None),
                safe_dt(getattr(cp, 'need_collected_at', None) if cp else None),
                safe_dt(getattr(cp, 'full_db_at', None) if cp else None),
                safe_dt(getattr(cp, 'sales_qualified_at', None) if cp else None),
                safe_str(getattr(cp, 'preferred_store', '') if cp else ''),
                msg_count,
            ])
            conv_count += 1

        for row in ws1.iter_rows(min_row=2, max_row=ws1.max_row):
            for cell in row:
                cell.border = thin_border
            # Format date columns
            for col_idx in [6, 7, 8, 14, 15, 16, 17]:
                row[col_idx - 1].number_format = date_fmt

        auto_width(ws1)
        self.stdout.write(self.style.SUCCESS(f'    → {conv_count:,} conversations'))

        # ════════════════════════════════════════════
        # SHEET 2: SALES LEADS
        # ════════════════════════════════════════════
        lead_count = 0
        if SalesLead:
            self.stdout.write('  [2/4] Xuất sales_leads...')
            ws2 = wb.create_sheet('sales_leads')

            lead_headers = [
                'id', 'conversation_id', 'customer_id',
                'status', 'priority', 'source_channel',
                'need_type', 'customer_need_detail',
                'created_at', 'updated_at',
                'qualified_at', 'first_human_touch_at',
                'customer_name', 'customer_phone', 'customer_address',
                'lead_score', 'temperature',
            ]
            ws2.append(lead_headers)
            style_header(ws2, len(lead_headers))

            leads = SalesLead.objects.filter(
                created_at__gte=window_start,
                created_at__lte=window_end,
            ).select_related('customer', 'conversation').order_by('-created_at')

            for lead in leads.iterator(chunk_size=500):
                cust = lead.customer
                ws2.append([
                    str(lead.id),
                    str(getattr(lead, 'conversation_id', '') or ''),
                    str(getattr(lead, 'customer_id', '') or ''),
                    getattr(lead, 'status', '') or '',
                    getattr(lead, 'priority', '') or '',
                    getattr(lead, 'source_channel', '') or '',
                    getattr(lead, 'need_type', '') or '',
                    safe_str(getattr(lead, 'customer_need_detail', ''), 300),
                    safe_dt(getattr(lead, 'created_at', None)),
                    safe_dt(getattr(lead, 'updated_at', None)),
                    safe_dt(getattr(lead, 'qualified_at', None)),
                    safe_dt(getattr(lead, 'first_human_touch_at', None)),
                    safe_str(getattr(cust, 'name', '') if cust else ''),
                    safe_str(getattr(cust, 'phone', '') if cust else ''),
                    safe_str(getattr(cust, 'address', '') if cust else ''),
                    getattr(lead, 'lead_score', None) or '',
                    safe_str(getattr(lead, 'temperature', '') if hasattr(lead, 'temperature') else ''),
                ])
                lead_count += 1

            for row in ws2.iter_rows(min_row=2, max_row=ws2.max_row):
                for cell in row:
                    cell.border = thin_border
                for col_idx in [9, 10, 11, 12]:
                    row[col_idx - 1].number_format = date_fmt

            auto_width(ws2)
            self.stdout.write(self.style.SUCCESS(f'    → {lead_count:,} leads'))
        else:
            self.stdout.write(self.style.WARNING('  [2/4] Bỏ qua sales_leads (model chưa có)'))

        # ════════════════════════════════════════════
        # SHEET 3: FLOWISE LOGS (chi phí & chất lượng)
        # ════════════════════════════════════════════
        log_count = 0
        if FlowiseLog:
            self.stdout.write('  [3/4] Xuất flowise_logs...')
            ws3 = wb.create_sheet('flowise_logs')

            log_headers = [
                'id', 'session_id', 'chatflow_id',
                'provider', 'model_name',
                'input_tokens', 'output_tokens', 'total_tokens',
                'estimated_cost_vnd',
                'is_error', 'issue_flags',
                'analysis_summary',
                'created_at',
            ]
            ws3.append(log_headers)
            style_header(ws3, len(log_headers))

            flowise_logs = FlowiseLog.objects.filter(
                created_at__gte=window_start,
                created_at__lte=window_end,
            ).order_by('-created_at')

            for log in flowise_logs.iterator(chunk_size=500):
                token_usage = getattr(log, 'token_usage', None) or {}
                cost = getattr(log, 'estimated_cost_vnd', None)
                ws3.append([
                    str(log.id),
                    getattr(log, 'session_id', '') or '',
                    getattr(log, 'chatflow_id', '') or '',
                    getattr(log, 'provider', '') or '',
                    getattr(log, 'model_name', '') or '',
                    token_usage.get('input_tokens') or token_usage.get('promptTokens') or '',
                    token_usage.get('output_tokens') or token_usage.get('completionTokens') or '',
                    token_usage.get('total_tokens') or token_usage.get('totalTokens') or '',
                    float(cost) if cost is not None else '',
                    'Có' if getattr(log, 'is_error', False) else '',
                    ', '.join(getattr(log, 'issue_flags', None) or []),
                    safe_str(getattr(log, 'analysis_summary', ''), 200),
                    safe_dt(getattr(log, 'created_at', None)),
                ])
                log_count += 1

            for row in ws3.iter_rows(min_row=2, max_row=ws3.max_row):
                for cell in row:
                    cell.border = thin_border
                row[12].number_format = date_fmt  # created_at

            auto_width(ws3)
            self.stdout.write(self.style.SUCCESS(f'    → {log_count:,} logs'))
        else:
            self.stdout.write(self.style.WARNING('  [3/4] Bỏ qua flowise_logs (model chưa có)'))

        # ════════════════════════════════════════════
        # SHEET 4: KPI EVENTS
        # ════════════════════════════════════════════
        event_count = 0
        if ConversationKPIEvent:
            self.stdout.write('  [4/4] Xuất kpi_events...')
            ws4 = wb.create_sheet('kpi_events')

            event_headers = [
                'id', 'conversation_id', 'customer_id', 'lead_id',
                'event_type', 'actor_type',
                'metadata',
                'created_at',
            ]
            ws4.append(event_headers)
            style_header(ws4, len(event_headers))

            events = ConversationKPIEvent.objects.filter(
                created_at__gte=window_start,
                created_at__lte=window_end,
            ).order_by('-created_at')

            for ev in events.iterator(chunk_size=500):
                ws4.append([
                    str(ev.id),
                    str(ev.conversation_id) if ev.conversation_id else '',
                    str(ev.customer_id) if ev.customer_id else '',
                    str(ev.lead_id) if ev.lead_id else '',
                    ev.event_type or '',
                    ev.actor_type or '',
                    safe_str(ev.metadata, 300),
                    safe_dt(ev.created_at),
                ])
                event_count += 1

            for row in ws4.iter_rows(min_row=2, max_row=ws4.max_row):
                for cell in row:
                    cell.border = thin_border
                row[7].number_format = date_fmt

            auto_width(ws4)
            self.stdout.write(self.style.SUCCESS(f'    → {event_count:,} events'))
        else:
            self.stdout.write(self.style.WARNING('  [4/4] Bỏ qua kpi_events (model chưa có)'))

        # ── Save ──
        wb.save(output_path)
        file_size = os.path.getsize(output_path)
        file_size_display = f'{file_size / 1024:.1f} KB' if file_size < 1024 * 1024 else f'{file_size / 1024 / 1024:.1f} MB'

        self.stdout.write('')
        self.stdout.write(self.style.SUCCESS(f'✓ Đã xuất thành công: {output_path} ({file_size_display})'))
        self.stdout.write(self.style.SUCCESS(f'  Conversations: {conv_count:,}'))
        self.stdout.write(self.style.SUCCESS(f'  Sales Leads:   {lead_count:,}'))
        self.stdout.write(self.style.SUCCESS(f'  Flowise Logs:  {log_count:,}'))
        self.stdout.write(self.style.SUCCESS(f'  KPI Events:    {event_count:,}'))
