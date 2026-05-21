#!/usr/bin/env python
"""
Kiểm tra tại sao conversation 25031719353111331 bị skip
"""
import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'chatdash.settings')
django.setup()

from core.models import Conversation
from core.facebook_models import FacebookPage

# Target PSID
psid = '25031719353111331'
session_id = f'facebook:{psid}'

print("=" * 80)
print(f"KIỂM TRA CONVERSATION: {session_id}")
print("=" * 80)

try:
    conv = Conversation.objects.get(session_id=session_id)
    print(f"\n✅ Tìm thấy conversation")
    print(f"   - ID: {conv.id}")
    print(f"   - user_id: {conv.user_id}")
    print(f"   - channel: {conv.channel}")
    
    # Check metadata
    metadata = conv.metadata or {}
    print(f"\n📋 Metadata:")
    for key, value in metadata.items():
        if isinstance(value, str) and len(value) > 60:
            print(f"   - {key}: {value[:60]}...")
        else:
            print(f"   - {key}: {value}")
    
    # Simulate sync logic
    print(f"\n🔍 SIMULATE SYNC LOGIC:")
    
    # Step 1: Check page_id
    page_id = metadata.get('page_id')
    print(f"\n1️⃣ Check page_id: {page_id}")
    
    if not page_id:
        active_pages = FacebookPage.objects.filter(is_active=True)
        default_page = active_pages.first() if active_pages.count() == 1 else None
        
        if default_page:
            print(f"   → Không có page_id nhưng có default page: {default_page.page_name}")
            print(f"   → SẼ DÙNG default page")
        elif active_pages.count() > 1:
            print(f"   → Không có page_id và có {active_pages.count()} pages")
            print(f"   → ❌ SẼ BỊ SKIP!")
        else:
            print(f"   → Không có page_id và không có active page")
            print(f"   → ❌ SẼ BỊ SKIP!")
    else:
        try:
            page = FacebookPage.objects.get(page_id=page_id, is_active=True)
            print(f"   → ✅ Page exists: {page.page_name}")
        except FacebookPage.DoesNotExist:
            print(f"   → ❌ Page NOT FOUND hoặc inactive")
            print(f"   → ❌ SẼ BỊ SKIP!")
    
    # Step 2: Check PSID
    psid_check = conv.user_id
    if not psid_check and session_id.startswith('facebook:'):
        psid_check = session_id.split(':', 1)[1]
    
    print(f"\n2️⃣ Check PSID: {psid_check}")
    if not psid_check:
        print(f"   → ❌ Không extract được PSID")
        print(f"   → ❌ SẼ BỊ SKIP!")
    else:
        print(f"   → ✅ PSID OK")
    
    # Step 3: Check profile (with force=true)
    force = True  # Simulate force=true
    user_name = metadata.get('user_name')
    user_avatar = metadata.get('user_avatar')
    
    print(f"\n3️⃣ Check profile (force={force}):")
    print(f"   - user_name: {user_name or 'N/A'}")
    print(f"   - user_avatar: {'CÓ' if user_avatar else 'KHÔNG'}")
    
    if not force and user_name and user_avatar:
        print(f"   → ❌ Đã có profile và force=False")
        print(f"   → ❌ SẼ BỊ SKIP!")
    else:
        print(f"   → ✅ Sẽ gọi Facebook API")
    
    print(f"\n" + "=" * 80)
    print(f"KẾT LUẬN")
    print(f"=" * 80)
    
    # Final check
    has_page = bool(page_id) or bool(FacebookPage.objects.filter(is_active=True).count() == 1)
    has_psid = bool(psid_check)
    should_fetch = force or not (user_name and user_avatar)
    
    if has_page and has_psid and should_fetch:
        print(f"\n✅ Conversation NÊN được sync")
        print(f"   - Page: ✅")
        print(f"   - PSID: ✅")
        print(f"   - Should fetch: ✅ (force={force})")
    else:
        print(f"\n❌ Conversation SẼ BỊ SKIP")
        print(f"   - Page: {'✅' if has_page else '❌'}")
        print(f"   - PSID: {'✅' if has_psid else '❌'}")
        print(f"   - Should fetch: {'✅' if should_fetch else '❌'}")
        
        if not has_page:
            print(f"\n💡 LÝ DO: Không có page_id hoặc không tìm thấy Page")
        elif not has_psid:
            print(f"\n💡 LÝ DO: Không extract được PSID")
        elif not should_fetch:
            print(f"\n💡 LÝ DO: Đã có profile và force=False")
    
except Conversation.DoesNotExist:
    print(f"\n❌ Không tìm thấy conversation: {session_id}")

