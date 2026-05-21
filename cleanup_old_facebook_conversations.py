#!/usr/bin/env python
"""
Script xoa hoac archive conversations thuoc Page cu
"""
import os
import sys
import django

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'chatdash.settings')
django.setup()

from core.models import Conversation, Message

def cleanup_old_page_conversations():
    """Xoa conversations thuoc Page cu"""
    
    old_page_id = '1681545482124069'
    
    print("\n" + "="*70)
    print("XOA CONVERSATIONS THUOC PAGE CU")
    print("="*70)
    
    # Tim conversations cua Page cu
    convs = Conversation.objects.filter(
        channel='facebook',
        metadata__page_id=old_page_id
    )
    
    count = convs.count()
    
    if count == 0:
        print("\n✅ Khong co conversation nao thuoc Page cu!")
        return
    
    print(f"\n📊 Tim thay {count} conversations thuoc Page cu:")
    print(f"   Page ID: {old_page_id}")
    print(f"   Page Name: Sửa điện thoại 398 Cầu Giấy")
    
    # Count messages
    session_ids = [conv.session_id for conv in convs]
    message_count = Message.objects.filter(session_id__in=session_ids).count()
    
    print(f"\n📨 Tong cong {message_count} messages trong {count} conversations")
    
    # List conversations
    print(f"\n📋 Danh sach conversations:")
    for i, conv in enumerate(convs[:5], 1):
        user_name = conv.metadata.get('user_name', 'Unknown') if conv.metadata else 'Unknown'
        msg_count = Message.objects.filter(session_id=conv.session_id).count()
        print(f"   {i}. {user_name} - {msg_count} messages (Last: {conv.last_message_at})")
    
    if count > 5:
        print(f"   ... va {count - 5} conversations khac")
    
    # Option to delete or archive
    print(f"\n⚠️  WARNING: Ban muon:")
    print(f"   1) XOA VINH VIEN conversations va messages")
    print(f"   2) ARCHIVE (danh dau la closed, giu du lieu)")
    print(f"   3) HUY BO")
    print(f"\nChon (1/2/3): ", end='')
    
    choice = input().strip()
    
    if choice == '1':
        # Delete permanently
        print(f"\n🗑️  CANH BAO: Dang xoa {count} conversations va {message_count} messages...")
        print(f"   Ban CO CHAC CHAN muon xoa vinh vien? (yes/no): ", end='')
        
        confirm = input().strip().lower()
        
        if confirm == 'yes':
            # Delete messages first
            Message.objects.filter(session_id__in=session_ids).delete()
            # Delete conversations
            convs.delete()
            
            print(f"\n✅ Da xoa {count} conversations va {message_count} messages!")
        else:
            print("\n❌ Da huy thao tac xoa!")
    
    elif choice == '2':
        # Archive
        print(f"\n📦 Dang archive {count} conversations...")
        
        updated = 0
        for conv in convs:
            conv.closed_at = conv.last_message_at  # Mark as closed
            if not conv.metadata:
                conv.metadata = {}
            conv.metadata['_archived'] = True
            conv.metadata['_archive_reason'] = 'Page da thay doi'
            conv.save()
            updated += 1
        
        print(f"\n✅ Da archive {updated} conversations!")
        print(f"   Conversations van con trong database nhung da danh dau closed")
    
    else:
        print("\n❌ Da huy thao tac!")

def main():
    cleanup_old_page_conversations()
    
    print("\n" + "="*70)
    print("Done!")
    print("="*70 + "\n")

if __name__ == '__main__':
    main()
