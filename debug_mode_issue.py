#!/usr/bin/env python3
"""
Debug script để kiểm tra vấn đề mode checking
"""
import requests
import json

# Configuration
BASE_URL = "https://chat.mobilecity.vn"  # Production URL
API_TOKEN = "REQUIRED_API_TOKEN_AT_RUNTIME"
HEADERS = {
    "Authorization": f"Bearer {API_TOKEN}",
    "Content-Type": "application/json"
}

def test_conversation_api():
    """Test API conversation endpoint"""
    print("🧪 Testing Conversation API...")
    
    # Test với session_id mẫu
    test_session_ids = [
        "web:user_123456789",
        "web:user_test",
        "facebook:1234567890"
    ]
    
    for session_id in test_session_ids:
        print(f"\n📋 Testing session_id: {session_id}")
        
        try:
            # Test GET conversation
            url = f"{BASE_URL}/api_dashboard/conversation/?session_id={session_id}"
            print(f"   URL: {url}")
            
            response = requests.get(url, headers=HEADERS, timeout=10)
            print(f"   Status: {response.status_code}")
            
            if response.status_code == 200:
                data = response.json()
                print("   ✅ Success")
                print(f"   Mode: {data.get('conversation', {}).get('mode', 'N/A')}")
                print(f"   Channel: {data.get('conversation', {}).get('channel', 'N/A')}")
                print(f"   User ID: {data.get('conversation', {}).get('user_id', 'N/A')}")
            elif response.status_code == 404:
                print("   ⚠️ Conversation not found (expected for test IDs)")
            else:
                print(f"   ❌ Error: {response.text}")
                
        except Exception as e:
            print(f"   ❌ Exception: {e}")

def test_mode_switch():
    """Test mode switching"""
    print("\n🧪 Testing Mode Switch...")
    
    # Tạo một conversation test
    test_session_id = "web:debug_test_user"
    
    try:
        # 1. Tạo conversation bằng cách gửi inbound message
        print(f"\n📝 Creating conversation: {test_session_id}")
        
        inbound_data = {
            "channel": "web",
            "user_id": "debug_test_user",
            "session_id": test_session_id,
            "message": {
                "type": "text",
                "text": "Test message for mode switching"
            }
        }
        
        response = requests.post(
            f"{BASE_URL}/api_dashboard/inbound/",
            headers=HEADERS,
            json=inbound_data,
            timeout=10
        )
        
        print(f"   Inbound Status: {response.status_code}")
        if response.status_code == 200:
            print("   ✅ Conversation created")
        else:
            print(f"   ❌ Error: {response.text}")
            return
        
        # 2. Kiểm tra mode hiện tại
        print(f"\n🔍 Checking current mode...")
        response = requests.get(
            f"{BASE_URL}/api_dashboard/conversation/?session_id={test_session_id}",
            headers=HEADERS,
            timeout=10
        )
        
        if response.status_code == 200:
            data = response.json()
            current_mode = data.get('conversation', {}).get('mode', 'bot')
            print(f"   Current mode: {current_mode}")
        else:
            print(f"   ❌ Error getting conversation: {response.text}")
            return
        
        # 3. Chuyển sang human mode
        print(f"\n👨‍💼 Switching to human mode...")
        mode_data = {
            "session_id": test_session_id,
            "mode": "human"
        }
        
        response = requests.post(
            f"{BASE_URL}/api_dashboard/mode/",
            headers=HEADERS,
            json=mode_data,
            timeout=10
        )
        
        print(f"   Mode switch Status: {response.status_code}")
        if response.status_code == 200:
            print("   ✅ Mode switched to human")
        else:
            print(f"   ❌ Error: {response.text}")
            return
        
        # 4. Kiểm tra mode sau khi chuyển
        print(f"\n🔍 Checking mode after switch...")
        response = requests.get(
            f"{BASE_URL}/api_dashboard/conversation/?session_id={test_session_id}",
            headers=HEADERS,
            timeout=10
        )
        
        if response.status_code == 200:
            data = response.json()
            new_mode = data.get('conversation', {}).get('mode', 'bot')
            print(f"   New mode: {new_mode}")
            
            if new_mode == 'human':
                print("   ✅ Mode switch successful!")
            else:
                print("   ❌ Mode switch failed!")
        else:
            print(f"   ❌ Error getting conversation: {response.text}")
        
        # 5. Chuyển lại bot mode
        print(f"\n🤖 Switching back to bot mode...")
        mode_data = {
            "session_id": test_session_id,
            "mode": "bot"
        }
        
        response = requests.post(
            f"{BASE_URL}/api_dashboard/mode/",
            headers=HEADERS,
            json=mode_data,
            timeout=10
        )
        
        print(f"   Mode switch Status: {response.status_code}")
        if response.status_code == 200:
            print("   ✅ Mode switched back to bot")
        else:
            print(f"   ❌ Error: {response.text}")
            
    except Exception as e:
        print(f"   ❌ Exception: {e}")

def test_widget_session_format():
    """Test session ID format từ widget"""
    print("\n🧪 Testing Widget Session Format...")
    
    # Simulate widget session ID generation
    channel = "web"
    user_id = "user_123456789"
    session_id = f"{channel}:{user_id}"
    
    print(f"   Channel: {channel}")
    print(f"   User ID: {user_id}")
    print(f"   Session ID: {session_id}")
    
    # Test với session ID này
    try:
        response = requests.get(
            f"{BASE_URL}/api_dashboard/conversation/?session_id={session_id}",
            headers=HEADERS,
            timeout=10
        )
        
        print(f"   Status: {response.status_code}")
        
        if response.status_code == 200:
            data = response.json()
            print("   ✅ Session ID format works")
            print(f"   Mode: {data.get('conversation', {}).get('mode', 'N/A')}")
        elif response.status_code == 404:
            print("   ⚠️ Session not found (normal for test)")
        else:
            print(f"   ❌ Error: {response.text}")
            
    except Exception as e:
        print(f"   ❌ Exception: {e}")

if __name__ == "__main__":
    print("🚀 Starting Mode Debug Tests...")
    print("=" * 60)
    
    # Test conversation API
    test_conversation_api()
    
    # Test mode switching
    test_mode_switch()
    
    # Test widget session format
    test_widget_session_format()
    
    print("\n" + "=" * 60)
    print("🏁 Debug tests completed!")
    print("\n📝 Next steps:")
    print("1. Check if conversation exists in database")
    print("2. Verify session_id format matches between widget and dashboard")
    print("3. Check browser console for JavaScript errors")
    print("4. Test with real session_id from your conversation")



