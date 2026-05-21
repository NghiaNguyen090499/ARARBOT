"""
Management command to update Zalo user profiles for existing conversations
"""
from django.core.management.base import BaseCommand
from core.models import Conversation
from core.zalo_models import ZaloOfficialAccount
from core.zalo_views import get_zalo_user_profile
import logging

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Update Zalo user profiles (avatar, name) for existing conversations'

    def add_arguments(self, parser):
        parser.add_argument(
            '--force',
            action='store_true',
            help='Force update even if profile already exists',
        )
        parser.add_argument(
            '--session-id',
            type=str,
            help='Update only specific session_id',
        )

    def handle(self, *args, **options):
        force = options.get('force', False)
        session_id_filter = options.get('session_id')
        
        # Get all Zalo conversations
        conversations = Conversation.objects.filter(channel='zalo')
        
        if session_id_filter:
            conversations = conversations.filter(session_id=session_id_filter)
        
        total = conversations.count()
        self.stdout.write(f'Found {total} Zalo conversation(s)')
        
        updated = 0
        failed = 0
        
        for conv in conversations:
            # Get OA from metadata
            oa_id = conv.metadata.get('oa_id') if conv.metadata else None
            if not oa_id:
                self.stdout.write(self.style.WARNING(f'⚠️  No OA ID in conversation {conv.session_id}'))
                continue
            
            try:
                oa = ZaloOfficialAccount.objects.get(oa_id=oa_id, is_active=True)
            except ZaloOfficialAccount.DoesNotExist:
                self.stdout.write(self.style.WARNING(f'⚠️  OA {oa_id} not found for {conv.session_id}'))
                continue
            
            # Check if already has profile
            metadata = conv.metadata or {}
            has_avatar = bool(metadata.get('user_avatar'))
            has_name = bool(metadata.get('user_name'))
            
            if not force and has_avatar and has_name:
                self.stdout.write(f'⏭️  Skipping {conv.session_id} (already has profile)')
                continue
            
            user_id = conv.user_id
            self.stdout.write(f'🔄 Updating profile for {conv.session_id} (user_id={user_id})...')
            
            try:
                user_profile = get_zalo_user_profile(oa, user_id)
                
                if user_profile:
                    # Extract avatar and name
                    avatar = user_profile.get('avatar') or user_profile.get('avatar_url') or ''
                    name = user_profile.get('display_name') or user_profile.get('user_name') or user_profile.get('name') or ''
                    
                    if avatar or name:
                        metadata = conv.metadata or {}
                        metadata.update({
                            'user_avatar': avatar,
                            'user_name': name,
                        })
                        conv.metadata = metadata
                        conv.save()
                        
                        updated += 1
                        self.stdout.write(self.style.SUCCESS(
                            f'✅ Updated {conv.session_id}: name="{name}", avatar={avatar[:50] if avatar else "N/A"}...'
                        ))
                    else:
                        self.stdout.write(self.style.WARNING(
                            f'⚠️  No avatar or name in profile for {conv.session_id}'
                        ))
                        failed += 1
                else:
                    self.stdout.write(self.style.WARNING(
                        f'⚠️  Failed to get profile for {conv.session_id}'
                    ))
                    failed += 1
                    
            except Exception as e:
                self.stdout.write(self.style.ERROR(
                    f'❌ Error updating {conv.session_id}: {str(e)}'
                ))
                failed += 1
        
        self.stdout.write(self.style.SUCCESS(
            f'\n✅ Completed: {updated} updated, {failed} failed, {total - updated - failed} skipped'
        ))

