#!/usr/bin/env python3
"""
Test script để kiểm tra API messages và raw field
"""
import requests
import json

# Configuration
BASE_URL = "https://chat.mobilecity.vn"
API_TOKEN = "REQUIRED_API_TOKEN_AT_RUNTIME"
HEADERS = {
    "Authorization": f"Bearer {API_TOKEN}",
    "Content-Type": "application/json"
}

def test_messages_api():
    """Test API messages với session ID thực"""
    print("🧪 Testing Messages API...")
    
    # Test với session ID thực từ conversation của bạn
    # Thay đổi session_id này thành session ID thực từ dashboard
    test_session_ids = [
        "web:user_123456789",  # Thay bằng session ID thực
        "web:debug_test_user",  # Session từ debug script
    ]
    
    for session_id in test_session_ids:
        print(f"\n📋 Testing session_id: {session_id}")
        
        try:
            # Test GET messages
            url = f"{BASE_URL}/api_dashboard/messages/?session_id={session_id}"
            print(f"   URL: {url}")
            
            response = requests.get(url, headers=HEADERS, timeout=10)
            print(f"   Status: {response.status_code}")
            
            if response.status_code == 200:
                data = response.json()
                messages = data.get('messages', [])
                
                print(f"   ✅ Success - {len(messages)} messages found")
                
                # Analyze message structure
                for i, msg in enumerate(messages[:3]):  # Show first 3 messages
                    print(f"\n   📨 Message {i+1}:")
                    print(f"      ID: {msg.get('id')}")
                    print(f"      Direction: {msg.get('direction')}")
                    print(f"      Text: {msg.get('text', '')[:50]}...")
                    print(f"      Has raw: {bool(msg.get('raw'))}")
                    print(f"      Raw: {msg.get('raw')}")
                    
                    # Check if it's from agent
                    raw = msg.get('raw', {})
                    if raw and raw.get('source') == 'agent':
                        print(f"      ✅ AGENT MESSAGE DETECTED!")
                    elif msg.get('direction') == 'out':
                        print(f"      🤖 Bot message")
                    else:
                        print(f"      👤 User message")
                        
            elif response.status_code == 404:
                print("   ⚠️ No messages found (normal for test IDs)")
            else:
                print(f"   ❌ Error: {response.text}")
                
        except Exception as e:
            print(f"   ❌ Exception: {e}")

def create_test_agent_message():
    """Tạo tin nhắn test từ agent"""
    print("\n🧪 Creating test agent message...")
    
    session_id = "web:debug_test_user"
    
    try:
        # 1. Tạo conversation nếu chưa có
        print(f"📝 Ensuring conversation exists: {session_id}")
        
        inbound_data = {
            "channel": "web",
            "user_id": "debug_test_user",
            "session_id": session_id,
            "message": {
                "type": "text",
                "text": "Test message for agent testing"
            }
        }
        
        response = requests.post(
            f"{BASE_URL}/api_dashboard/inbound/",
            headers=HEADERS,
            json=inbound_data,
            timeout=10
        )
        
        if response.status_code == 200:
            print("   ✅ Conversation ready")
        else:
            print(f"   ⚠️ Conversation creation: {response.status_code}")
        
        # 2. Gửi tin nhắn từ agent
        print(f"👨‍💼 Sending agent message...")
        
        send_data = {
            "session_id": session_id,
            "text": "Hello from agent test!"
        }
        
        response = requests.post(
            f"{BASE_URL}/api_dashboard/send/",
            headers=HEADERS,
            json=send_data,
            timeout=10
        )
        
        print(f"   Send Status: {response.status_code}")
        
        if response.status_code == 200:
            result = response.json()
            print("   ✅ Agent message sent successfully")
            print(f"   Message ID: {result.get('message_id')}")
        else:
            print(f"   ❌ Error: {response.text}")
            return
        
        # 3. Kiểm tra messages sau khi gửi
        print(f"🔍 Checking messages after agent send...")
        
        response = requests.get(
            f"{BASE_URL}/api_dashboard/messages/?session_id={session_id}",
            headers=HEADERS,
            timeout=10
        )
        
        if response.status_code == 200:
            data = response.json()
            messages = data.get('messages', [])
            
            print(f"   📨 Found {len(messages)} messages")
            
            # Tìm tin nhắn từ agent
            agent_messages = []
            for msg in messages:
                if msg.get('direction') == 'out':
                    raw = msg.get('raw', {})
                    if raw and raw.get('source') == 'agent':
                        agent_messages.append(msg)
            
            print(f"   👨‍💼 Found {len(agent_messages)} agent messages")
            
            for msg in agent_messages:
                print(f"      - ID: {msg.get('id')}")
                print(f"      - Text: {msg.get('text')}")
                print(f"      - Raw: {msg.get('raw')}")
                
        else:
            print(f"   ❌ Error checking messages: {response.text}")
            
    except Exception as e:
        print(f"   ❌ Exception: {e}")

if __name__ == "__main__":
    print("🚀 Starting Messages API Tests...")
    print("=" * 60)
    
    # Test existing messages
    test_messages_api()
    
    # Create and test agent message
    create_test_agent_message()
    
    print("\n" + "=" * 60)
    print("🏁 Messages API tests completed!")
    print("\n📝 Next steps:")
    print("1. Check if messages have 'raw' field")
    print("2. Verify agent messages have 'raw.source = agent'")
    print("3. Test with real session_id from your conversation")
    print("4. Check widget console for updated logs")



