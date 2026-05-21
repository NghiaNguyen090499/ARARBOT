#!/usr/bin/env python3
"""
Test script để kiểm tra các sửa lỗi API
"""
import requests
import json
import time

# Configuration
BASE_URL = "http://localhost:8000"
API_TOKEN = "REQUIRED_API_TOKEN_AT_RUNTIME"
HEADERS = {
    "Authorization": f"Bearer {API_TOKEN}",
    "Content-Type": "application/json"
}

def test_api_send():
    """Test API send với các trường hợp khác nhau"""
    print("🧪 Testing API Send...")
    
    # Test data
    test_cases = [
        {
            "name": "Valid message",
            "data": {
                "session_id": "test:123456",
                "text": "Hello from agent test"
            },
            "expected_status": 200
        },
        {
            "name": "Empty text",
            "data": {
                "session_id": "test:123456",
                "text": ""
            },
            "expected_status": 400
        },
        {
            "name": "Missing session_id",
            "data": {
                "text": "Hello"
            },
            "expected_status": 400
        },
        {
            "name": "Invalid session_id format",
            "data": {
                "session_id": "test@#$%",
                "text": "Hello"
            },
            "expected_status": 400
        },
        {
            "name": "Text too long",
            "data": {
                "session_id": "test:123456",
                "text": "x" * 4001
            },
            "expected_status": 400
        }
    ]
    
    for test_case in test_cases:
        print(f"\n📋 Testing: {test_case['name']}")
        try:
            response = requests.post(
                f"{BASE_URL}/api_dashboard/send/",
                headers=HEADERS,
                json=test_case["data"],
                timeout=10
            )
            
            print(f"   Status: {response.status_code}")
            print(f"   Expected: {test_case['expected_status']}")
            
            if response.status_code == test_case['expected_status']:
                print("   ✅ PASS")
            else:
                print("   ❌ FAIL")
                
            # Print response for debugging
            try:
                response_data = response.json()
                print(f"   Response: {json.dumps(response_data, indent=2)}")
            except:
                print(f"   Response: {response.text}")
                
        except Exception as e:
            print(f"   ❌ ERROR: {e}")

def test_api_messages():
    """Test API messages để kiểm tra không có duplicate"""
    print("\n🧪 Testing API Messages...")
    
    try:
        response = requests.get(
            f"{BASE_URL}/api_dashboard/messages/?session_id=test:123456",
            headers=HEADERS,
            timeout=10
        )
        
        print(f"   Status: {response.status_code}")
        
        if response.status_code == 200:
            data = response.json()
            messages = data.get('messages', [])
            
            print(f"   Total messages: {len(messages)}")
            
            # Check for duplicates
            agent_messages = [msg for msg in messages if msg.get('direction') == 'agent']
            out_messages = [msg for msg in messages if msg.get('direction') == 'out']
            
            print(f"   Agent messages: {len(agent_messages)}")
            print(f"   Out messages: {len(out_messages)}")
            
            # Check for duplicate content
            texts = [msg.get('text') for msg in messages if msg.get('text')]
            unique_texts = set(texts)
            
            if len(texts) == len(unique_texts):
                print("   ✅ No duplicate messages found")
            else:
                print("   ❌ Duplicate messages detected!")
                print(f"   Total: {len(texts)}, Unique: {len(unique_texts)}")
                
        else:
            print(f"   ❌ API Error: {response.text}")
            
    except Exception as e:
        print(f"   ❌ ERROR: {e}")

def test_api_info():
    """Test API info endpoint"""
    print("\n🧪 Testing API Info...")
    
    try:
        response = requests.get(
            f"{BASE_URL}/api_dashboard/",
            headers=HEADERS,
            timeout=10
        )
        
        print(f"   Status: {response.status_code}")
        
        if response.status_code == 200:
            data = response.json()
            print("   ✅ API Info working")
            print(f"   API: {data.get('api')}")
            print(f"   Version: {data.get('version')}")
        else:
            print(f"   ❌ API Error: {response.text}")
            
    except Exception as e:
        print(f"   ❌ ERROR: {e}")

if __name__ == "__main__":
    print("🚀 Starting API Tests...")
    print("=" * 50)
    
    # Test API info first
    test_api_info()
    
    # Test API send
    test_api_send()
    
    # Test API messages
    test_api_messages()
    
    print("\n" + "=" * 50)
    print("🏁 Tests completed!")
    print("\n📝 Notes:")
    print("- Make sure Django server is running on localhost:8000")
    print("- Check that test session_id exists in database")
    print("- Verify API token is correct")



