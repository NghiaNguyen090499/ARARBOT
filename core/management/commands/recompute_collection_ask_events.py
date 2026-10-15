"""
Chấm lại sự kiện KPI 11/12 của một công ty bằng luật hiện hành.

VÌ SAO: ``*_should_ask``/``*_asked``/``*_ask_missed`` được ghi lúc bot trả lời, bằng luật của
lúc đó. Sửa luật (15/10: bộ từ theo ngành healthcare, và "khai thác trước, xin số sau") chỉ
có tác dụng với câu bot MỚI, nên KPI của kỳ đang xem vẫn mang số cũ.

Mỗi LƯỢT bot (các sự kiện cùng phiên ghi cách nhau dưới ``SAME_TURN``) được chấm lại từ câu
bot lưu trong FlowiseLog của lượt đó:
- bot có hỏi không: chấm lại bằng bộ từ hiện hành;
- có nên hỏi không: với "nhu cầu" ở ngành ``need_before_phone``, bỏ cơ hội nếu lượt đó bot
  đang xin SĐT hoặc phiên đã có SĐT trước thời điểm đó. Ngoài ra giữ nguyên quyết định cũ,
  vì nó phụ thuộc trạng thái hội thoại lúc đó và không dựng lại được.
Rồi đưa sự kiện của lượt về đúng tập: {should_ask nếu nên hỏi} + {asked nếu có hỏi}
+ {ask_missed nếu nên hỏi mà không hỏi}. Ưu tiên giữ nguyên hoặc đổi loại sự kiện có sẵn,
chỉ tạo mới khi thiếu.

Mặc định chỉ in số liệu; thêm ``--apply`` mới ghi.

    python manage.py recompute_collection_ask_events --company ircvn --days 30
    python manage.py recompute_collection_ask_events --company ircvn --days 30 --apply
"""
from collections import Counter
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from core.kpi import bot_reply_asks_for_need, bot_reply_asks_for_phone, need_ask_not_due

# Sự kiện được ghi ngay sau khi lưu FlowiseLog của lượt đó (cùng request).
PAIR_WINDOW = timedelta(seconds=30)
SAME_TURN = timedelta(seconds=3)
MATCHERS = {'phone': bot_reply_asks_for_phone, 'need': bot_reply_asks_for_need}


class Command(BaseCommand):
    help = 'Chấm lại sự kiện *_should_ask/*_asked/*_ask_missed (KPI 11/12) bằng luật hiện hành.'

    def add_arguments(self, parser):
        parser.add_argument('--company', required=True, help='Mã công ty (core_company.code).')
        parser.add_argument('--days', type=int, default=30)
        parser.add_argument('--apply', action='store_true', help='Ghi thay đổi (mặc định chỉ chạy thử).')

    def handle(self, *args, **options):
        from core.admin_models import Company
        from core.models import ConversationKPIEvent, Customer, FlowiseLog

        company = Company.objects.filter(code=options['company']).first()
        if company is None:
            raise CommandError(f"Không có công ty mã {options['company']!r}")
        industry = (company.industry or '').strip()
        since = timezone.now() - timedelta(days=options['days'])
        apply = options['apply']
        self.stdout.write(
            f"Công ty {company.code} · ngành {industry or '(trống: bộ từ mặc định)'} · "
            f"từ {since:%d/%m/%Y} · {'GHI' if apply else 'CHẠY THỬ'}"
        )

        def phone_known_at(event):
            if ConversationKPIEvent.objects.filter(
                session_id=event.session_id,
                event_type='phone_collected',
                created_at__lte=event.created_at,
            ).exists():
                return True
            if event.conversation_id:
                collected = (
                    Customer.objects.filter(conversation_id=event.conversation_id)
                    .values_list('phone_collected_at', flat=True)
                    .first()
                )
                return bool(collected and collected <= event.created_at)
            return False

        for field, matcher in MATCHERS.items():
            should_t, asked_t, missed_t = f'{field}_should_ask', f'{field}_asked', f'{field}_ask_missed'
            events = list(
                ConversationKPIEvent.objects.filter(
                    conversation__company=company,
                    event_type__in=(should_t, asked_t, missed_t),
                    source='flowise_log',
                    created_at__gte=since,
                ).order_by('session_id', 'created_at')
            )
            turns = []
            for event in events:
                last = turns[-1] if turns else None
                if last and last[0].session_id == event.session_id and event.created_at - last[0].created_at < SAME_TURN:
                    last.append(event)
                else:
                    turns.append([event])

            before = Counter(event.event_type for event in events)
            after = Counter()
            stats = Counter()
            plan = []  # (action, event, new_type)
            for turn in turns:
                anchor = turn[0]
                log = (
                    FlowiseLog.objects.filter(
                        session_id=anchor.session_id,
                        created_at__lte=anchor.created_at,
                        created_at__gte=anchor.created_at - PAIR_WINDOW,
                    )
                    .order_by('-created_at')
                    .only('response_text')
                    .first()
                )
                existing = [event.event_type for event in turn]
                if log is None:
                    stats['không_có_log'] += 1
                    after.update(existing)
                    continue
                text = log.response_text or ''
                asked_now = matcher(text, industry)
                due = should_t in existing
                if due and field == 'need' and need_ask_not_due(
                    industry=industry, response_text=text, phone_known=phone_known_at(anchor),
                ):
                    due = False
                    stats['bỏ_cơ_hội_khi_xin_hoặc_đã_có_SĐT'] += 1

                desired = ([should_t] if due else []) + ([asked_t] if asked_now else [])
                if due and not asked_now:
                    desired.append(missed_t)
                after.update(desired)
                if sorted(desired) == sorted(existing):
                    stats['giữ_nguyên'] += 1
                    continue
                stats['lượt_đổi'] += 1

                remaining = list(desired)
                leftovers = []
                for event in turn:
                    if event.event_type in remaining:
                        remaining.remove(event.event_type)
                    else:
                        leftovers.append(event)
                for event in leftovers:
                    if remaining:
                        plan.append(('convert', event, remaining.pop(0)))
                    else:
                        plan.append(('delete', event, None))
                for new_type in remaining:
                    plan.append(('create', anchor, new_type))

            self.stdout.write(f"[{field}] {len(turns)} lượt · " + ' · '.join(f'{k}={v}' for k, v in sorted(stats.items())))
            for label, counts in (('trước', before), ('sau', after)):
                should, missed = counts[should_t], counts[missed_t]
                rate = f'{missed * 100 / should:.1f}%' if should else '—'
                self.stdout.write(
                    f"[{field}] {label}: should_ask={should} asked={counts[asked_t]} missed={missed} → bỏ sót {rate}"
                )
            actions = Counter(action for action, _, _ in plan)
            self.stdout.write(f"[{field}] thay đổi: " + (' · '.join(f'{k}={v}' for k, v in sorted(actions.items())) or 'không có'))

            if not apply or not plan:
                continue
            now_iso = timezone.now().isoformat()
            with transaction.atomic():
                for action, event, new_type in plan:
                    if action == 'delete':
                        event.delete()
                    elif action == 'convert':
                        metadata = dict(event.metadata or {})
                        metadata.update({'recomputed_from': event.event_type, 'recomputed_at': now_iso})
                        event.event_type = new_type
                        event.actor_type = 'bot' if new_type == asked_t else 'system'
                        event.metadata = metadata
                        event.save(update_fields=['event_type', 'actor_type', 'metadata'])
                    else:
                        ConversationKPIEvent.objects.create(
                            conversation_id=event.conversation_id,
                            session_id=event.session_id,
                            event_type=new_type,
                            actor_type='bot' if new_type == asked_t else 'system',
                            source=event.source,
                            metadata={'recomputed_at': now_iso},
                            created_at=event.created_at,
                        )
            self.stdout.write(f"[{field}] ĐÃ GHI {len(plan)} thay đổi")
