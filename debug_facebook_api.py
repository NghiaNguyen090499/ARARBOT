#!/usr/bin/env python
"""
Script debug Facebook API để kiểm tra tại sao không lấy được profile
"""
import os
import django
import requests

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'chatdash.settings')
django.setup()

from core.models import Conversation
from core.facebook_models import FacebookPage

def test_facebook_api():
    """Test gọi Facebook API trực tiếp"""
    print("=" * 80)
    print("DEBUG FACEBOOK GRAPH API - USER PROFILE")
    print("=" * 80)
    
    # 1. Lấy FacebookPage
    pages = FacebookPage.objects.filter(is_active=True)
    if not pages.exists():
        print("\n❌ Không có FacebookPage active!")
        return
    
    page = pages.first()
    print(f"\n✅ Sử dụng Page: {page.page_name}")
    print(f"   - Page ID: {page.page_id}")
    
    # 2. Check token
    token = page.get_valid_token()
    if not token:
        print(f"\n❌ Không có valid token!")
        print(f"   - Token expires at: {page.token_expires_at}")
        return
    
    print(f"   - Token: {token[:20]}...{token[-10:] if len(token) > 30 else ''}")
    
    from django.utils import timezone
    if page.token_expires_at:
        time_left = page.token_expires_at - timezone.now()
        days_left = time_left.days
        print(f"   - Token expires: {page.token_expires_at} ({days_left} ngày còn lại)")
    
    # 3. Lấy danh sách conversations
    convs = Conversation.objects.filter(session_id__startswith='facebook:')
    print(f"\n📋 Tìm thấy {convs.count()} Facebook conversations")
    
    # 4. Test từng PSID
    print("\n" + "=" * 80)
    print("TEST FACEBOOK API CHO TỪNG PSID")
    print("=" * 80)
    
    for i, conv in enumerate(convs, 1):
        # Extract PSID
        psid = conv.user_id
        if not psid and conv.session_id.startswith('facebook:'):
            psid = conv.session_id.split(':', 1)[1]
        
        print(f"\n{i}. Session: {conv.session_id}")
        print(f"   PSID: {psid}")
        
        # Check nếu là test data
        if psid in ['fb_user_123', 'user123', 'user456', 'user789']:
            print(f"   ⚠️ Đây là TEST DATA → Facebook API sẽ không có profile")
            continue
        
        # Gọi Facebook Graph API
        try:
            url = f'https://graph.facebook.com/v18.0/{psid}'
            params = {
                'fields': 'first_name,last_name,profile_pic',
                'access_token': token
            }
            
            print(f"   📡 Calling: GET {url}")
            print(f"       fields: first_name,last_name,profile_pic")
            
            response = requests.get(url, params=params, timeout=10)
            print(f"   📡 Status: {response.status_code}")
            
            if response.status_code == 200:
                data = response.json()
                first_name = data.get('first_name', '')
                last_name = data.get('last_name', '')
                profile_pic = data.get('profile_pic', '')
                
                print(f"   ✅ SUCCESS!")
                print(f"       Name: {first_name} {last_name}")
                print(f"       Avatar: {profile_pic[:60] if profile_pic else 'N/A'}...")
            else:
                error_data = response.json()
                error = error_data.get('error', {})
                error_msg = error.get('message', 'Unknown')
                error_code = error.get('code', 'N/A')
                error_type = error.get('type', 'N/A')
                
                print(f"   ❌ ERROR!")
                print(f"       Code: {error_code}")
                print(f"       Type: {error_type}")
                print(f"       Message: {error_msg}")
                
                # Giải thích lỗi
                if error_code == 100 or error_code == '100':
                    print(f"\n   💡 NGUYÊN NHÂN:")
                    print(f"       - User ĐÃ XÓA conversation với Page")
                    print(f"       - Hoặc Page không có quyền truy cập user này")
                    print(f"       - Profile sẽ tự động lấy khi user GỬI TIN NHẮN MỚI")
                elif error_code == 190 or error_code == '190':
                    print(f"\n   💡 NGUYÊN NHÂN:")
                    print(f"       - Access token HẾT HẠN hoặc KHÔNG HỢP LỆ")
                    print(f"       - Cần refresh token: POST /facebook/api/pages/{page.page_id}/refresh/")
                
        except Exception as e:
            print(f"   ❌ Exception: {str(e)}")
    
    # 5. Tổng kết
    print("\n" + "=" * 80)
    print("KẾT LUẬN")
    print("=" * 80)
    
    test_psids = ['fb_user_123', 'user123', 'user456', 'user789']
    real_convs = [c for c in convs if not any(test_id in c.session_id for test_id in test_psids)]
    test_convs = [c for c in convs if any(test_id in c.session_id for test_id in test_psids)]
    
    print(f"\n📊 Phân loại conversations:")
    print(f"   - Real conversations: {len(real_convs)}")
    print(f"   - Test data: {len(test_convs)}")
    
    if test_convs:
        print(f"\n⚠️ Test data sẽ LUÔN LỖI (không phải PSID thật):")
        for c in test_convs:
            print(f"   - {c.session_id}")
    
    print(f"\n💡 KHUYẾN NGHỊ:")
    print(f"   1. Test data → Xóa hoặc bỏ qua")
    print(f"   2. Real conversations lỗi Code 100 → User đã xóa conversation")
    print(f"      → Profile sẽ tự động lấy khi user gửi tin nhắn mới")
    print(f"   3. Lỗi Code 190 → Refresh token:")
    print(f"      POST https://chat.mobilecity.vn/facebook/api/pages/{page.page_id}/refresh/")

if __name__ == '__main__':
    test_facebook_api()

