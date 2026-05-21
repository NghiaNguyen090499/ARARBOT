"""
Django management command to cleanup Flowise sessions after 6 hours of inactivity
Usage: python manage.py cleanup_flowise_sessions

Logic:
- Tìm các conversation có tin nhắn cuối cùng từ bot/agent (direction='out' hoặc 'agent')
- Kiểm tra nếu đã quá 6 giờ kể từ tin nhắn cuối cùng
- Xóa session từ Flowise API
"""
import logging
from datetime import timedelta
from django.core.management.base import BaseCommand
from django.utils import timezone
from django.db.models import Max, Q

from core.models import Conversation, Message
from core.flowise_utils import delete_flowise_session
from django.conf import settings

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Cleanup Flowise sessions after 6 hours of customer inactivity'

    def add_arguments(self, parser):
        parser.add_argument(
            '--hours',
            type=int,
            default=6,
            help='Number of hours of inactivity before cleanup (default: 6)'
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Dry run mode - do not actually delete sessions'
        )
        parser.add_argument(
            '--chatflow-id',
            type=str,
            default=None,
            help='Flowise chatflow ID (default: from settings.FLOWISE_FLOW_ID)'
        )

    def handle(self, *args, **options):
        hours = options['hours']
        dry_run = options['dry_run']
        chatflow_id = options['chatflow_id'] or getattr(settings, 'FLOWISE_FLOW_ID', None)
        
        if not chatflow_id:
            self.stdout.write(self.style.ERROR('❌ FLOWISE_FLOW_ID not found in settings'))
            return
        
        self.stdout.write(self.style.SUCCESS(f'🧹 Starting Flowise session cleanup...'))
        if dry_run:
            self.stdout.write(self.style.WARNING('🧪 DRY RUN MODE - No sessions will be deleted'))
        
        self.stdout.write(f'⏰ Inactivity threshold: {hours} hours')
        self.stdout.write(f'📋 Chatflow ID: {chatflow_id}')
        
        # Tính thời điểm cutoff (6 giờ trước)
        cutoff_time = timezone.now() - timedelta(hours=hours)
        
        # Tìm các conversation có tin nhắn cuối cùng từ bot/agent (không phải từ user)
        # Tin nhắn cuối cùng phải là direction='out' hoặc 'agent'
        # Và timestamp phải < cutoff_time (đã quá 6 giờ)
        
        # Lấy danh sách session_id và timestamp cuối cùng
        last_messages = Message.objects.values('session_id').annotate(
            last_ts=Max('ts')
        ).filter(
            last_ts__lt=cutoff_time  # Tin nhắn cuối cùng phải < cutoff_time
        )
        
        # Lọc các session có tin nhắn cuối cùng từ bot/agent
        sessions_to_cleanup = []
        for msg_data in last_messages:
            session_id = msg_data['session_id']
            last_ts = msg_data['last_ts']
            
            # Lấy tin nhắn cuối cùng của session này (theo timestamp đã biết)
            last_message = Message.objects.filter(
                session_id=session_id,
                ts=last_ts
            ).first()
            
            if last_message and last_message.direction in ['out', 'agent']:
                # Tin nhắn cuối cùng là từ bot/agent, và đã quá 6 giờ
                sessions_to_cleanup.append({
                    'session_id': session_id,
                    'last_message_time': last_message.ts,
                    'last_direction': last_message.direction
                })
        
        self.stdout.write(f'📊 Found {len(sessions_to_cleanup)} sessions to cleanup')
        
        if not sessions_to_cleanup:
            self.stdout.write(self.style.SUCCESS('✅ No sessions need cleanup'))
            return
        
        # Thống kê
        results = {
            'total': len(sessions_to_cleanup),
            'deleted': 0,
            'failed': 0,
            'not_found': 0,
            'skipped': 0
        }
        
        # Xóa từng session
        for session_data in sessions_to_cleanup:
            session_id = session_data['session_id']
            last_message_time = session_data['last_message_time']
            last_direction = session_data['last_direction']
            
            # Tính thời gian không hoạt động
            hours_inactive = (timezone.now() - last_message_time).total_seconds() / 3600
            
            self.stdout.write(f'\n🔍 Session: {session_id}')
            self.stdout.write(f'   Last message: {last_message_time} ({last_direction})')
            self.stdout.write(f'   Inactive for: {hours_inactive:.1f} hours')
            
            if dry_run:
                self.stdout.write(self.style.WARNING(f'   🧪 DRY RUN - Would delete session'))
                results['skipped'] += 1
                continue
            
            # Xóa session từ Flowise
            # session_id có format: channel:user_id (ví dụ: zalo:123456, facebook:789012)
            # Flowise sử dụng sessionId trong query parameter
            success, error_msg = delete_flowise_session(
                chatflow_id=chatflow_id,
                session_id=session_id
            )
            
            if success:
                self.stdout.write(self.style.SUCCESS(f'   ✅ Session deleted successfully'))
                results['deleted'] += 1
            elif error_msg and 'not found' in error_msg.lower():
                self.stdout.write(self.style.WARNING(f'   ⚠️ Session not found in Flowise (may have been deleted already)'))
                results['not_found'] += 1
            else:
                self.stdout.write(self.style.ERROR(f'   ❌ Failed to delete: {error_msg}'))
                results['failed'] += 1
        
        # Tóm tắt kết quả
        self.stdout.write('\n' + '='*60)
        self.stdout.write(self.style.SUCCESS('📊 Cleanup Summary:'))
        self.stdout.write(f'   Total sessions found: {results["total"]}')
        self.stdout.write(self.style.SUCCESS(f'   ✅ Deleted: {results["deleted"]}'))
        if results['not_found'] > 0:
            self.stdout.write(self.style.WARNING(f'   ⚠️ Not found: {results["not_found"]}'))
        if results['failed'] > 0:
            self.stdout.write(self.style.ERROR(f'   ❌ Failed: {results["failed"]}'))
        if results['skipped'] > 0:
            self.stdout.write(f'   🧪 Skipped (dry run): {results["skipped"]}')
        
        self.stdout.write('='*60)

