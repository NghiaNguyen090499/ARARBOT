#!/usr/bin/env python3
"""
Test script để debug message deduplication issue
Chạy: python test_dashboard_api.py
"""
import requests
import json
import time
from datetime import datetime, timedelta

# Configuration
BASE_URL = "http://localhost:8000"
API_TOKEN = "your_token_here"  # Replace with your token
HEADERS = {
    "Authorization": f"Bearer {API_TOKEN}",
    "Content-Type": "application/json"
}

# Test data
SESSION_ID = f"web:test_{int(time.time())}"
USER_ID = "test_user_123"

def log(message, level="INFO"):
    """Print formatted log message"""
    timestamp = datetime.now().strftime("%H:%M:%S")
    print(f"[{timestamp}] {level:8} | {message}")

def test_connection():
    """Test API connection"""
    log("Testing connection...", "TEST")
    try:
        response = requests.get(f"{BASE_URL}/api_dashboard/", headers=HEADERS, timeout=5)
        if response.status_code == 200:
            log("✅ Connection successful", "SUCCESS")
            return True
        else:
            log(f"❌ Connection failed: {response.status_code}", "ERROR")
            return False
    except Exception as e:
        log(f"❌ Connection error: {e}", "ERROR")
        return False

def send_user_message(text):
    """Send a user message"""
    log(f"Sending user message: '{text}'", "TEST")
    try:
        data = {
            "channel": "web",
            "user_id": USER_ID,
            "session_id": SESSION_ID,
            "message": {
                "type": "text",
                "text": text,
                "attachments": []
            },
            "timestamp": int(time.time() * 1000),
            "raw": {"source": "test_script"}
        }
        
        response = requests.post(
            f"{BASE_URL}/api_dashboard/inbound/",
            headers=HEADERS,
            json=data,
            timeout=5
        )
        
        if response.status_code == 200:
            result = response.json()
            log(f"✅ Message sent: {result}", "SUCCESS")
            return result
        else:
            log(f"❌ Failed: {response.status_code} - {response.text}", "ERROR")
            return None
    except Exception as e:
        log(f"❌ Error: {e}", "ERROR")
        return None

def send_bot_response(text):
    """Send a bot response"""
    log(f"Sending bot response: '{text}'", "TEST")
    try:
        data = {
            "session_id": SESSION_ID,
            "text": text
        }
        
        response = requests.post(
            f"{BASE_URL}/api_dashboard/send/",
            headers=HEADERS,
            json=data,
            timeout=5
        )
        
        if response.status_code == 200:
            result = response.json()
            log(f"✅ Bot response sent: {result}", "SUCCESS")
            if 'message_id' in result:
                log(f"   Message ID: {result['message_id']}", "INFO")
            return result
        else:
            log(f"❌ Failed: {response.status_code} - {response.text}", "ERROR")
            return None
    except Exception as e:
        log(f"❌ Error: {e}", "ERROR")
        return None

def get_all_messages():
    """Get all messages for session"""
    log("Getting all messages...", "TEST")
    try:
        response = requests.get(
            f"{BASE_URL}/api_dashboard/messages/?session_id={SESSION_ID}",
            headers=HEADERS,
            timeout=5
        )
        
        if response.status_code == 200:
            result = response.json()
            messages = result.get('messages', [])
            log(f"✅ Got {len(messages)} messages", "SUCCESS")
            
            for i, msg in enumerate(messages):
                direction = msg.get('direction', 'unknown').upper()
                text = msg.get('text', '')[:50]
                msg_id = msg.get('id', '')[:8]
                log(f"   [{i}] {direction}: {text}... (ID: {msg_id}...)", "INFO")
            
            return messages
        else:
            log(f"❌ Failed: {response.status_code}", "ERROR")
            return None
    except Exception as e:
        log(f"❌ Error: {e}", "ERROR")
        return None

def get_new_messages(since=None):
    """Get messages since timestamp"""
    if since is None:
        since = (datetime.now() - timedelta(minutes=5)).isoformat() + "Z"
    
    log(f"Getting messages since: {since}", "TEST")
    try:
        response = requests.get(
            f"{BASE_URL}/api_dashboard/messages/?session_id={SESSION_ID}&since={since}",
            headers=HEADERS,
            timeout=5
        )
        
        if response.status_code == 200:
            result = response.json()
            messages = result.get('messages', [])
            log(f"✅ Got {len(messages)} new messages", "SUCCESS")
            
            for i, msg in enumerate(messages):
                direction = msg.get('direction', 'unknown').upper()
                text = msg.get('text', '')[:50]
                msg_id = msg.get('id', '')[:8]
                log(f"   [{i}] {direction}: {text}... (ID: {msg_id}...)", "INFO")
            
            return messages
        else:
            log(f"❌ Failed: {response.status_code}", "ERROR")
            return None
    except Exception as e:
        log(f"❌ Error: {e}", "ERROR")
        return None

def get_conversation():
    """Get conversation info"""
    log("Getting conversation info...", "TEST")
    try:
        response = requests.get(
            f"{BASE_URL}/api_dashboard/conversation/?session_id={SESSION_ID}",
            headers=HEADERS,
            timeout=5
        )
        
        if response.status_code == 200:
            result = response.json()
            conv = result.get('conversation', {})
            log(f"✅ Conversation info:", "SUCCESS")
            log(f"   Mode: {conv.get('mode')}", "INFO")
            log(f"   Channel: {conv.get('channel')}", "INFO")
            log(f"   User ID: {conv.get('user_id')}", "INFO")
            return conv
        else:
            log(f"❌ Failed: {response.status_code}", "ERROR")
            return None
    except Exception as e:
        log(f"❌ Error: {e}", "ERROR")
        return None

def test_deduplication():
    """Test message deduplication"""
    log("=" * 60, "TEST")
    log("TEST: Message Deduplication", "TEST")
    log("=" * 60, "TEST")
    
    # Test 1: Same content, different messages
    log("\n[Test 1] Send same content twice", "TEST")
    send_user_message("ok")
    time.sleep(1)
    send_user_message("ok")
    time.sleep(1)
    
    messages = get_all_messages()
    if messages:
        ok_messages = [m for m in messages if m.get('text') == 'ok']
        if len(ok_messages) == 2:
            log("✅ PASS: Both 'ok' messages appear (different IDs)", "SUCCESS")
        else:
            log(f"❌ FAIL: Expected 2 'ok' messages, got {len(ok_messages)}", "ERROR")
    
    # Test 2: Bot response
    log("\n[Test 2] Send bot response", "TEST")
    bot_result = send_bot_response("Hello from bot")
    time.sleep(1)
    
    messages = get_all_messages()
    if messages:
        bot_messages = [m for m in messages if m.get('direction') == 'out']
        if len(bot_messages) > 0:
            log(f"✅ PASS: Bot message appears ({len(bot_messages)} total)", "SUCCESS")
        else:
            log("❌ FAIL: Bot message not found", "ERROR")
    
    # Test 3: Get new messages
    log("\n[Test 3] Get new messages (polling)", "TEST")
    since = (datetime.now() - timedelta(seconds=30)).isoformat() + "Z"
    new_messages = get_new_messages(since)
    if new_messages and len(new_messages) > 0:
        log(f"✅ PASS: Got {len(new_messages)} new messages", "SUCCESS")
    else:
        log("❌ FAIL: No new messages found", "ERROR")

def main():
    """Main test function"""
    log("=" * 60, "INFO")
    log("Dashboard API Test Script", "INFO")
    log("=" * 60, "INFO")
    log(f"Session ID: {SESSION_ID}", "INFO")
    log(f"Base URL: {BASE_URL}", "INFO")
    log("", "INFO")
    
    # Test connection
    if not test_connection():
        log("Cannot connect to API. Exiting.", "ERROR")
        return
    
    log("", "INFO")
    
    # Run tests
    test_deduplication()
    
    log("", "INFO")
    log("=" * 60, "INFO")
    log("Tests completed", "INFO")
    log("=" * 60, "INFO")

if __name__ == "__main__":
    main()

