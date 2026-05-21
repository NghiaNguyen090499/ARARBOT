#!/usr/bin/env python
"""
Script xoa conversations thuoc Page cu - TRUC TIEP khong can confirm
"""
import os
import sys
import django

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'chatdash.settings')
django.setup()

from core.models import Conversation, Message

def delete_old_conversations():
    """Xoa conversations thuoc Page cu"""
    
    old_page_id = '1681545482124069'
    
    print("="*70)
    print("XOA CONVERSATIONS THUOC PAGE CU")
    print("="*70)
    
    # Tim conversations cua Page cu
    convs = Conversation.objects.filter(
        channel='facebook',
        metadata__page_id=old_page_id
    )
    
    count = convs.count()
    
    if count == 0:
        print("\nKhong co conversation nao thuoc Page cu!")
        return
    
    # Count messages
    session_ids = [conv.session_id for conv in convs]
    message_count = Message.objects.filter(session_id__in=session_ids).count()
    
    print(f"\nTim thay: {count} conversations, {message_count} messages")
    print(f"Page ID: {old_page_id}")
    print(f"Page Name: Sua dien thoai 398 Cau Giay")
    
    # Delete messages first
    print(f"\nDang xoa {message_count} messages...")
    deleted_msg = Message.objects.filter(session_id__in=session_ids).delete()
    print(f"Da xoa {deleted_msg[0]} messages")
    
    # Delete conversations
    print(f"\nDang xoa {count} conversations...")
    deleted_conv = convs.delete()
    print(f"Da xoa {deleted_conv[0]} conversations")
    
    print(f"\nHoan tat! Da xoa {count} conversations va {message_count} messages!")
    print("="*70)

if __name__ == '__main__':
    delete_old_conversations()
