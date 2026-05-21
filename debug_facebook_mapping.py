#!/usr/bin/env python
"""
Debug script - Kiem tra conversation mapping voi Facebook Pages
"""
import os
import sys
import django

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'chatdash.settings')
django.setup()

from core.models import Conversation, Message
from core.facebook_models import FacebookPage
from django.utils import timezone

def check_conversation_page_mapping():
    """Kiem tra conversation co map dung Page khong"""
    print("\n" + "="*70)
    print("KIEM TRA CONVERSATION <-> PAGE MAPPING")
    print("="*70)
    
    # Get all active Pages
    pages = FacebookPage.objects.filter(is_active=True)
    print(f"\nActive Pages: {pages.count()}")
    for page in pages:
        print(f"  - {page.page_name} (ID: {page.page_id})")
    
    # Get all Facebook conversations
    convs = Conversation.objects.filter(channel='facebook').order_by('-last_message_at')
    print(f"\nTotal Facebook Conversations: {convs.count()}")
    
    # Group by page_id
    page_mapping = {}
    no_page_id = []
    
    for conv in convs:
        page_id = conv.metadata.get('page_id') if conv.metadata else None
        
        if not page_id:
            no_page_id.append(conv)
        else:
            page_id_str = str(page_id)
            if page_id_str not in page_mapping:
                page_mapping[page_id_str] = {
                    'conversations': [],
                    'page_name': conv.metadata.get('page_name', 'Unknown') if conv.metadata else 'Unknown',
                    'exists_in_db': FacebookPage.objects.filter(page_id=page_id_str).exists()
                }
            page_mapping[page_id_str]['conversations'].append(conv)
    
    # Print results
    print("\n" + "-"*70)
    print("CONVERSATIONS BY PAGE:")
    print("-"*70)
    
    for page_id, data in page_mapping.items():
        conv_count = len(data['conversations'])
        status = "OK" if data['exists_in_db'] else "MISSING"
        icon = "✅" if data['exists_in_db'] else "❌"
        
        print(f"\n{icon} Page ID: {page_id} [{status}]")
        print(f"   Page Name: {data['page_name']}")
        print(f"   Conversations: {conv_count}")
        
        if not data['exists_in_db']:
            print(f"   ⚠️  WARNING: Page khong ton tai trong database!")
            print(f"   💡 Can tao Page voi page_id={page_id} hoac cap nhat metadata")
    
    if no_page_id:
        print(f"\n❌ {len(no_page_id)} conversations KHONG co page_id trong metadata!")
        print("   Danh sach:")
        for conv in no_page_id[:5]:  # Show first 5
            print(f"   - {conv.session_id} (Last message: {conv.last_message_at})")

def check_specific_conversation(psid):
    """Kiem tra mot conversation cu the"""
    print(f"\n" + "="*70)
    print(f"KIEM TRA CONVERSATION: {psid}")
    print("="*70)
    
    session_id = f"facebook:{psid}"
    
    try:
        conv = Conversation.objects.get(session_id=session_id)
        print(f"\n✅ Conversation tim thay!")
        print(f"   Session ID: {conv.session_id}")
        print(f"   User ID: {conv.user_id}")
        print(f"   Channel: {conv.channel}")
        print(f"   Mode: {conv.mode}")
        print(f"   Last Message: {conv.last_message_at}")
        
        if conv.metadata:
            print(f"\n   Metadata:")
            print(f"   - page_id: {conv.metadata.get('page_id', 'NOT SET')}")
            print(f"   - page_name: {conv.metadata.get('page_name', 'NOT SET')}")
            print(f"   - user_name: {conv.metadata.get('user_name', 'NOT SET')}")
            
            # Check if this page exists
            page_id = conv.metadata.get('page_id')
            if page_id:
                page = FacebookPage.objects.filter(page_id=str(page_id)).first()
                if page:
                    print(f"\n   ✅ Page TON TAI trong database!")
                    print(f"   - Page Name: {page.page_name}")
                    print(f"   - Page ID: {page.page_id}")
                    print(f"   - Active: {page.is_active}")
                    print(f"   - Token Valid: {page.is_token_valid()}")
                else:
                    print(f"\n   ❌ Page KHONG TON TAI trong database!")
                    print(f"   💡 Can tao Page voi page_id={page_id}")
            else:
                print(f"\n   ❌ Conversation KHONG co page_id!")
        else:
            print(f"\n   ❌ Conversation KHONG co metadata!")
        
        # Check messages
        msg_count = Message.objects.filter(session_id=session_id).count()
        print(f"\n   Messages: {msg_count}")
        
        if msg_count > 0:
            latest_msg = Message.objects.filter(session_id=session_id).order_by('-ts').first()
            print(f"   Latest: {latest_msg.text[:50]}... ({latest_msg.direction})")
    
    except Conversation.DoesNotExist:
        print(f"\n❌ Conversation KHONG tim thay!")

def fix_missing_page_metadata():
    """Fix conversations khong co page_id"""
    print(f"\n" + "="*70)
    print("FIX MISSING PAGE METADATA")
    print("="*70)
    
    # Get conversations without page_id
    convs = Conversation.objects.filter(channel='facebook')
    missing = []
    
    for conv in convs:
        if not conv.metadata or not conv.metadata.get('page_id'):
            missing.append(conv)
    
    if not missing:
        print("\n✅ Tat ca conversations deu co page_id!")
        return
    
    print(f"\n⚠️  Tim thay {len(missing)} conversations thieu page_id")
    
    # Get first active page as default
    default_page = FacebookPage.objects.filter(is_active=True).first()
    
    if not default_page:
        print("❌ Khong co Page nao active! Khong the fix.")
        return
    
    print(f"\n💡 Se dung Page mac dinh: {default_page.page_name} ({default_page.page_id})")
    print(f"   Ban co muon cap nhat {len(missing)} conversations? (y/n): ", end='')
    
    # Auto confirm for now
    confirm = 'y'  # input().strip().lower()
    
    if confirm == 'y':
        updated = 0
        for conv in missing:
            if not conv.metadata:
                conv.metadata = {}
            conv.metadata['page_id'] = default_page.page_id
            conv.metadata['page_name'] = default_page.page_name
            conv.save()
            updated += 1
        
        print(f"\n✅ Da cap nhat {updated} conversations!")
    else:
        print("\n❌ Huy thao tac.")

def main():
    print("\n" + "="*70)
    print("FACEBOOK CONVERSATION DEBUG TOOL")
    print("="*70)
    
    # Check overall mapping
    check_conversation_page_mapping()
    
    # Check specific troublesome conversation from logs
    check_specific_conversation("25031719353111331")
    
    # Offer to fix
    print("\n" + "="*70)
    print("Done!")
    print("="*70 + "\n")

if __name__ == '__main__':
    main()
