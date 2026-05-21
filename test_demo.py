#!/usr/bin/env python
"""
Demo script để test Chat Dashboard API

Chạy sau khi đã:
1. python manage.py migrate
2. python manage.py create_token "demo"
3. python manage.py runserver

Usage:
    python test_demo.py YOUR_API_TOKEN
"""

import sys
import json
import time
import requests

BASE_URL = 'http://localhost:8000'


def test_inbound(token, session_id='facebook:demo123', text='Xin chào, tôi cần hỗ trợ'):
    """Test POST /api/inbound"""
    print(f'\n📥 Testing inbound message...')
    
    url = f'{BASE_URL}/api/inbound'
    headers = {
        'Authorization': f'Bearer {token}',
        'Content-Type': 'application/json'
    }
    payload = {
        'channel': 'facebook',
        'user_id': 'demo123',
        'session_id': session_id,
        'message': {
            'type': 'text',
            'text': text,
            'attachments': []
        },
        'timestamp': int(time.time() * 1000),
        'raw': {}
    }
    
    response = requests.post(url, headers=headers, json=payload)
    print(f'Status: {response.status_code}')
    print(f'Response: {response.json()}')
    
    return response.status_code == 200


def test_send(token, session_id='facebook:demo123', text='Xin chào! Tôi có thể giúp gì cho bạn?'):
    """Test POST /api/send"""
    print(f'\n📤 Testing send message...')
    
    url = f'{BASE_URL}/api/send'
    headers = {
        'Authorization': f'Bearer {token}',
        'Content-Type': 'application/json'
    }
    payload = {
        'session_id': session_id,
        'text': text
    }
    
    response = requests.post(url, headers=headers, json=payload)
    print(f'Status: {response.status_code}')
    print(f'Response: {response.json()}')
    
    return response.status_code == 200


def test_mode(token, session_id='facebook:demo123', mode='human'):
    """Test POST /api/mode"""
    print(f'\n🔄 Testing mode change to {mode}...')
    
    url = f'{BASE_URL}/api/mode'
    headers = {
        'Authorization': f'Bearer {token}',
        'Content-Type': 'application/json'
    }
    payload = {
        'session_id': session_id,
        'mode': mode
    }
    
    response = requests.post(url, headers=headers, json=payload)
    print(f'Status: {response.status_code}')
    print(f'Response: {response.json()}')
    
    return response.status_code == 200


def test_get_conversations(token):
    """Test GET /api/conversations"""
    print(f'\n📋 Testing get conversations...')
    
    url = f'{BASE_URL}/api/conversations'
    headers = {
        'Authorization': f'Bearer {token}'
    }
    
    response = requests.get(url, headers=headers)
    print(f'Status: {response.status_code}')
    data = response.json()
    print(f'Total conversations: {data.get("total_count", 0)}')
    
    if data.get('conversations'):
        print(f'First conversation: {data["conversations"][0]["session_id"]}')
    
    return response.status_code == 200


def test_get_messages(token, session_id='facebook:demo123'):
    """Test GET /api/messages"""
    print(f'\n💬 Testing get messages...')
    
    url = f'{BASE_URL}/api/messages?session_id={session_id}'
    headers = {
        'Authorization': f'Bearer {token}'
    }
    
    response = requests.get(url, headers=headers)
    print(f'Status: {response.status_code}')
    data = response.json()
    print(f'Total messages: {len(data.get("messages", []))}')
    
    for msg in data.get('messages', []):
        print(f'  - [{msg["direction"]}] {msg["text"][:50]}...')
    
    return response.status_code == 200


def test_get_conversation(token, session_id='facebook:demo123'):
    """Test GET /api/conversation"""
    print(f'\n🔍 Testing get conversation metadata...')
    
    url = f'{BASE_URL}/api/conversation?session_id={session_id}'
    headers = {
        'Authorization': f'Bearer {token}'
    }
    
    response = requests.get(url, headers=headers)
    print(f'Status: {response.status_code}')
    data = response.json()
    
    if data.get('conversation'):
        conv = data['conversation']
        print(f'Session ID: {conv["session_id"]}')
        print(f'Channel: {conv["channel"]}')
        print(f'Mode: {conv["mode"]}')
        print(f'User ID: {conv["user_id"]}')
    
    return response.status_code == 200


def main():
    if len(sys.argv) < 2:
        print('❌ Error: Missing API token')
        print('\nUsage:')
        print('  python test_demo.py YOUR_API_TOKEN')
        print('\nCreate token with:')
        print('  python manage.py create_token "demo"')
        sys.exit(1)
    
    token = sys.argv[1]
    session_id = 'facebook:demo123'
    
    print('=' * 60)
    print('🚀 Chat Dashboard API Test Demo')
    print('=' * 60)
    print(f'Base URL: {BASE_URL}')
    print(f'Session ID: {session_id}')
    print('=' * 60)
    
    # Test sequence
    tests = [
        ('Inbound Message', lambda: test_inbound(token, session_id)),
        ('Get Conversations', lambda: test_get_conversations(token)),
        ('Get Conversation', lambda: test_get_conversation(token, session_id)),
        ('Get Messages', lambda: test_get_messages(token, session_id)),
        ('Change Mode to Human', lambda: test_mode(token, session_id, 'human')),
        ('Send Agent Message', lambda: test_send(token, session_id)),
        ('Get Messages Again', lambda: test_get_messages(token, session_id)),
        ('Change Mode to Bot', lambda: test_mode(token, session_id, 'bot')),
    ]
    
    passed = 0
    failed = 0
    
    for name, test_func in tests:
        try:
            if test_func():
                passed += 1
                print(f'✅ {name} - PASSED')
            else:
                failed += 1
                print(f'❌ {name} - FAILED')
        except Exception as e:
            failed += 1
            print(f'❌ {name} - ERROR: {e}')
        
        time.sleep(0.5)  # Small delay between tests
    
    # Summary
    print('\n' + '=' * 60)
    print('📊 Test Summary')
    print('=' * 60)
    print(f'✅ Passed: {passed}/{len(tests)}')
    print(f'❌ Failed: {failed}/{len(tests)}')
    print('=' * 60)
    
    if failed == 0:
        print('\n🎉 All tests passed!')
        print(f'\n👉 Open browser: {BASE_URL}/c/{session_id}')
    else:
        print('\n⚠️  Some tests failed. Check server logs.')
        sys.exit(1)


if __name__ == '__main__':
    main()

