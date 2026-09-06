"""
Phát sự kiện realtime xuống WebSocket.

Tách khỏi ``core.views`` để những module gửi tin (``core.messaging``,
``core.draft_utils``) dùng lại được mà không phải import ngược vào views —
views vốn đã bị facebook_views/zalo_views import nên chiều ngược lại sẽ tạo
vòng import. ``core.views`` re-export lại đúng các tên này, nên mọi chỗ đang
``from core.views import sync_broadcast_message_to_websocket`` vẫn chạy.
"""
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer


async def broadcast_message_to_websocket(session_id, message_data):
    """
    Broadcast message to WebSocket clients
    """
    try:
        channel_layer = get_channel_layer()
        # Sanitize session_id for group name (same as in consumer)
        safe_session_id = session_id.replace(':', '_').replace('/', '_').replace(' ', '_')
        room_group_name = f'conversation_{safe_session_id}'
        
        # Send to conversation group
        await channel_layer.group_send(
            room_group_name,
            {
                'type': 'message_update',
                'message': message_data
            }
        )
        
        # Also broadcast to dashboard for real-time updates
        await channel_layer.group_send(
            'dashboard_updates',
            {
                'type': 'new_message',
                'message': message_data
            }
        )
        
        print(f"Broadcasted message to WebSocket: {session_id}")
    except Exception as e:
        print(f"Error broadcasting to WebSocket: {e}")

def sync_broadcast_message_to_websocket(session_id, message_data):
    """
    Synchronous wrapper for WebSocket broadcasting
    """
    try:
        async_to_sync(broadcast_message_to_websocket)(session_id, message_data)
    except Exception as e:
        print(f"Error in sync WebSocket broadcast: {e}")

async def broadcast_conversation_update_to_dashboard(conversation_data):
    """
    Broadcast conversation update to dashboard
    """
    try:
        channel_layer = get_channel_layer()
        
        await channel_layer.group_send(
            'dashboard_updates',
            {
                'type': 'conversation_update',
                'conversation': conversation_data
            }
        )
        print(f"Broadcasted conversation update to dashboard")
    except Exception as e:
        print(f"Error broadcasting conversation update: {e}")

def sync_broadcast_conversation_update_to_dashboard(conversation_data):
    """
    Synchronous wrapper for conversation update broadcasting
    """
    try:
        async_to_sync(broadcast_conversation_update_to_dashboard)(conversation_data)
    except Exception as e:
        print(f"Error in sync conversation broadcast: {e}")
async def broadcast_new_conversation_to_dashboard(conversation_data):
    """
    Broadcast new conversation to dashboard when a new user messages
    """
    try:
        channel_layer = get_channel_layer()
        
        await channel_layer.group_send(
            'dashboard_updates',
            {
                'type': 'new_conversation',
                'conversation': conversation_data
            }
        )
        print(f"Broadcasted new conversation to dashboard: {conversation_data.get('session_id')}")
    except Exception as e:
        print(f"Error broadcasting new conversation: {e}")

def sync_broadcast_new_conversation_to_dashboard(conversation_data):
    """
    Synchronous wrapper for new conversation broadcasting
    """
    try:
        async_to_sync(broadcast_new_conversation_to_dashboard)(conversation_data)
    except Exception as e:
        print(f"Error in sync new conversation broadcast: {e}")


async def broadcast_draft_event(event_type, draft_data):
    """
    Báo cho trang duyệt tin biết có nháp mới hoặc nháp vừa được xử lý.

    Dùng chung group ``dashboard_updates`` đã có sẵn thay vì mở group riêng:
    nhân viên trực chat và người duyệt tin thường là cùng một người, cùng một
    kết nối WebSocket.
    """
    try:
        channel_layer = get_channel_layer()
        await channel_layer.group_send(
            'dashboard_updates',
            {
                'type': 'draft_event',
                'event': event_type,
                'draft': draft_data,
            }
        )
    except Exception as e:
        print(f"Error broadcasting draft event: {e}")


def sync_broadcast_draft_event(event_type, draft_data):
    """Synchronous wrapper cho ``broadcast_draft_event``."""
    try:
        async_to_sync(broadcast_draft_event)(event_type, draft_data)
    except Exception as e:
        print(f"Error in sync draft broadcast: {e}")
