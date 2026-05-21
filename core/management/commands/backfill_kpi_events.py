"""
Backfill KPI events from existing normalized data.

Usage:
    python manage.py backfill_kpi_events
    python manage.py backfill_kpi_events --days 30
    python manage.py backfill_kpi_events --reset
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.kpi import (
    QUALIFIED_LEAD_STATUSES,
    mark_full_db_if_ready,
    record_ai_usage_cost,
    record_kpi_event,
)
from core.models import AIUsageCost, Conversation, ConversationKPIEvent, Customer, FlowiseLog
from core.sales_models import SalesActivity, SalesCustomer, SalesLead


class Command(BaseCommand):
    help = 'Backfill ConversationKPIEvent and AIUsageCost rows from existing data.'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=0, help='Only backfill rows created/updated in the last N days')
        parser.add_argument('--reset', action='store_true', help='Delete existing KPI events and AI usage cost rows first')
        parser.add_argument('--skip-cost', action='store_true', help='Skip AIUsageCost backfill')

    def handle(self, *args, **options):
        if options['reset']:
            event_deleted, _ = ConversationKPIEvent.objects.all().delete()
            cost_deleted, _ = AIUsageCost.objects.all().delete()
            self.stdout.write(self.style.WARNING(f'Reset KPI data: events={event_deleted}, ai_costs={cost_deleted}'))

        window_start = None
        if options['days'] and options['days'] > 0:
            window_start = timezone.now() - timedelta(days=options['days'])

        stats = {
            'events': 0,
            'timestamps': 0,
            'costs': 0,
        }

        def in_window(qs, field='created_at'):
            if not window_start:
                return qs
            return qs.filter(**{f'{field}__gte': window_start})

        def record_once(event_type, *, source, conversation=None, customer=None, sales_customer=None, lead=None, session_id='', actor_type='system', metadata=None, created_at=None):
            qs = ConversationKPIEvent.objects.filter(event_type=event_type, source=source)
            if lead is not None:
                qs = qs.filter(lead=lead)
            elif sales_customer is not None:
                qs = qs.filter(sales_customer=sales_customer)
            elif customer is not None:
                qs = qs.filter(customer=customer)
            elif conversation is not None:
                qs = qs.filter(conversation=conversation)
            elif session_id:
                qs = qs.filter(session_id=session_id)
            if metadata and metadata.get('flowise_log_id'):
                qs = qs.filter(metadata__flowise_log_id=metadata['flowise_log_id'])
            if qs.exists():
                return None
            event = record_kpi_event(
                event_type,
                conversation=conversation,
                customer=customer,
                sales_customer=sales_customer,
                lead=lead,
                session_id=session_id,
                actor_type=actor_type,
                source=source,
                metadata=metadata,
                created_at=created_at,
            )
            if event:
                stats['events'] += 1
            return event

        for customer in in_window(Customer.objects.select_related('conversation'), 'updated_at').iterator(chunk_size=500):
            fields = []
            event_conversation = customer.conversation
            ts = customer.created_at or timezone.now()
            if customer.phone and not customer.phone_collected_at:
                customer.phone_collected_at = ts
                fields.append('phone_collected_at')
            if (customer.needs_latest or customer.needs_list) and not customer.need_collected_at:
                customer.need_collected_at = ts
                fields.append('need_collected_at')
            if customer.address and not customer.address_collected_at:
                customer.address_collected_at = ts
                fields.append('address_collected_at')
            if fields:
                customer.save(update_fields=fields + ['updated_at'])
                stats['timestamps'] += len(fields)
            if customer.phone:
                record_once('phone_collected', source='backfill_customer', conversation=event_conversation, customer=customer, metadata={'phone': customer.phone}, created_at=customer.phone_collected_at or ts)
            if customer.needs_latest or customer.needs_list:
                record_once('need_collected', source='backfill_customer', conversation=event_conversation, customer=customer, metadata={'need': customer.needs_latest}, created_at=customer.need_collected_at or ts)
            if customer.address:
                record_once('address_collected', source='backfill_customer', conversation=event_conversation, customer=customer, metadata={'has_address': True}, created_at=customer.address_collected_at or ts)
            if mark_full_db_if_ready(conversation=event_conversation, customer=customer, source='backfill_customer'):
                stats['timestamps'] += 1

        for sales_customer in in_window(SalesCustomer.objects.all(), 'updated_at').iterator(chunk_size=500):
            fields = []
            ts = sales_customer.created_at or timezone.now()
            if sales_customer.phone and not sales_customer.phone_collected_at:
                sales_customer.phone_collected_at = ts
                fields.append('phone_collected_at')
            if (sales_customer.need_type_latest or sales_customer.need_type_list) and not sales_customer.need_collected_at:
                sales_customer.need_collected_at = ts
                fields.append('need_collected_at')
            if sales_customer.address and not sales_customer.address_collected_at:
                sales_customer.address_collected_at = ts
                fields.append('address_collected_at')
            if fields:
                sales_customer.save(update_fields=fields + ['updated_at'])
                stats['timestamps'] += len(fields)
            if sales_customer.phone:
                record_once('phone_collected', source='backfill_sales_customer', sales_customer=sales_customer, metadata={'phone': sales_customer.phone}, created_at=sales_customer.phone_collected_at or ts)
            if sales_customer.need_type_latest or sales_customer.need_type_list:
                record_once('need_collected', source='backfill_sales_customer', sales_customer=sales_customer, metadata={'need': sales_customer.need_type_latest}, created_at=sales_customer.need_collected_at or ts)
            if sales_customer.address:
                record_once('address_collected', source='backfill_sales_customer', sales_customer=sales_customer, metadata={'has_address': True}, created_at=sales_customer.address_collected_at or ts)
            if mark_full_db_if_ready(sales_customer=sales_customer, source='backfill_sales_customer'):
                stats['timestamps'] += 1

        for lead in in_window(SalesLead.objects.select_related('conversation', 'customer'), 'created_at').iterator(chunk_size=500):
            record_once(
                'lead_created',
                source='backfill_sales_lead',
                conversation=lead.conversation,
                sales_customer=lead.customer,
                lead=lead,
                metadata={'need_type': lead.need_type, 'product': lead.product_interest_text},
                created_at=lead.created_at,
            )
            fields = []
            if lead.status in QUALIFIED_LEAD_STATUSES and not lead.qualified_at:
                lead.qualified_at = lead.updated_at or lead.created_at
                fields.append('qualified_at')
            first_human = (
                SalesActivity.objects
                .filter(lead=lead, performed_by__isnull=False)
                .order_by('created_at')
                .first()
            )
            if first_human and not lead.first_human_touch_at:
                lead.first_human_touch_at = first_human.created_at
                fields.append('first_human_touch_at')
            if fields:
                lead.save(update_fields=fields + ['updated_at'])
                stats['timestamps'] += len(fields)
            if lead.qualified_at:
                record_once('lead_qualified', source='backfill_sales_lead', conversation=lead.conversation, sales_customer=lead.customer, lead=lead, created_at=lead.qualified_at)
            if lead.first_human_touch_at:
                record_once('human_followup_first', source='backfill_sales_lead', conversation=lead.conversation, sales_customer=lead.customer, lead=lead, created_at=lead.first_human_touch_at)
            if mark_full_db_if_ready(conversation=lead.conversation, sales_customer=lead.customer, lead=lead, source='backfill_sales_lead'):
                stats['timestamps'] += 1

        for conversation in in_window(Conversation.objects.all(), 'created_at').iterator(chunk_size=500):
            if conversation.mode == 'human' or conversation.first_escalated_to_human_at:
                ts = conversation.first_escalated_to_human_at or conversation.last_agent_reply_at or conversation.last_message_at or conversation.created_at
                fields = []
                if not conversation.first_escalated_to_human_at:
                    conversation.first_escalated_to_human_at = ts
                    fields.append('first_escalated_to_human_at')
                if not conversation.escalation_reason:
                    conversation.escalation_reason = 'backfill_human_mode'
                    fields.append('escalation_reason')
                if not conversation.escalation_source:
                    conversation.escalation_source = 'backfill'
                    fields.append('escalation_source')
                if fields:
                    conversation.save(update_fields=fields)
                    stats['timestamps'] += len(fields)
                record_once(
                    'conversation_escalated',
                    source='backfill_conversation',
                    conversation=conversation,
                    actor_type='system',
                    metadata={'mode': conversation.mode, 'reason': conversation.escalation_reason},
                    created_at=ts,
                )

        if not options['skip_cost']:
            existing_cost_log_ids = set(
                AIUsageCost.objects
                .exclude(flowise_log_id__isnull=True)
                .values_list('flowise_log_id', flat=True)
            )
            existing_flag_log_ids = {
                str(value)
                for value in (
                    ConversationKPIEvent.objects
                    .filter(source='backfill_flowise_log')
                    .values_list('metadata__flowise_log_id', flat=True)
                )
                if value
            }
            flowise_logs = FlowiseLog.objects.defer(
                'source_documents',
                'sql_result',
                'agent_flow_data',
                'agent_reasoning',
            )
            for log in in_window(flowise_logs, 'created_at').iterator(chunk_size=500):
                if log.id not in existing_cost_log_ids:
                    cost = record_ai_usage_cost(
                        flowise_log=log,
                        response_data=log.full_response,
                        token_usage=log.token_usage,
                        session_id=log.session_id,
                    )
                    if cost:
                        stats['costs'] += 1
                        existing_cost_log_ids.add(log.id)
                log_id = str(log.id)
                if log.issue_flags and log_id not in existing_flag_log_ids:
                    event = record_kpi_event(
                        'conversation_flagged',
                        session_id=log.session_id,
                        actor_type='system',
                        source='backfill_flowise_log',
                        metadata={
                            'flowise_log_id': log_id,
                            'issue_flags': log.issue_flags,
                            'analysis_summary': log.analysis_summary,
                        },
                        created_at=log.created_at,
                    )
                    if event:
                        stats['events'] += 1
                        existing_flag_log_ids.add(log_id)

        self.stdout.write(self.style.SUCCESS(
            f"Backfill complete: events={stats['events']}, timestamps={stats['timestamps']}, ai_costs={stats['costs']}"
        ))
