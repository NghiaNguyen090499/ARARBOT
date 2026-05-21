#!/usr/bin/env python3
"""
Test script để kiểm tra API endpoints
"""
import requests
import json

# Configuration
BASE_URL = "http://127.0.0.1:8002"  # Local server
TOKEN = "REQUIRED_API_TOKEN_AT_RUNTIME"

def test_api_endpoint(endpoint, method="GET", data=None):
    """Test một API endpoint"""
    url = f"{BASE_URL}{endpoint}"
    headers = {
        "Authorization": f"Bearer {TOKEN}",
        "Content-Type": "application/json"
    }
    
    print(f"\n🔧 Testing {method} {endpoint}")
    print(f"URL: {url}")
    
    try:
        if method == "GET":
            response = requests.get(url, headers=headers, timeout=10)
        elif method == "POST":
            response = requests.post(url, headers=headers, json=data, timeout=10)
        
        print(f"Status: {response.status_code}")
        print(f"Headers: {dict(response.headers)}")
        
        # Check if response is JSON
        try:
            json_data = response.json()
            print(f"JSON Response: {json.dumps(json_data, indent=2, ensure_ascii=False)}")
        except:
            print(f"Text Response (first 200 chars): {response.text[:200]}...")
            
    except Exception as e:
        print(f"Error: {e}")

def main():
    print("🧪 Testing Mobile City Chat Dashboard API")
    print("=" * 50)
    
    # Test API info endpoint
    test_api_endpoint("/api")
    
    # Test conversations endpoint
    test_api_endpoint("/api/conversations")
    
    # Test inbound endpoint with sample data
    sample_data = {
        "channel": "web",
        "user_id": "test_user_123",
        "session_id": "web:test_user_123",
        "message": {
            "type": "text",
            "text": "Test message",
            "attachments": []
        },
        "timestamp": 1698000000000,
        "raw": {
            "source": "test-script"
        }
    }
    test_api_endpoint("/api/inbound", "POST", sample_data)

if __name__ == "__main__":
    main()
