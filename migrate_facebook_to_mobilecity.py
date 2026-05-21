#!/usr/bin/env python
"""
Script migrate tất cả Facebook Pages không có company sang Mobile City company mặc định

Usage:
    python migrate_facebook_to_mobilecity.py

Tác dụng:
- Tìm tất cả FacebookPage không có company (company=None)
- Gán company=Mobile City cho các Page này
- Tránh duplicate pages trong tương lai
"""
import os
import sys
import django

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'chatdash.settings')
django.setup()

from core.facebook_models import FacebookPage
from core.admin_models import get_or_create_default_company, Company


def migrate_facebook_pages():
    """
    Migrate tất cả Facebook Pages không có company sang Mobile City
    """
    print('=' * 80)
    print('🔄 MIGRATE FACEBOOK PAGES TO MOBILE CITY COMPANY')
    print('=' * 80)
    print()
    
    # 1. Lấy hoặc tạo Mobile City company
    print('📌 Step 1: Getting/Creating Mobile City company...')
    company = get_or_create_default_company()
    
    if not company:
        print('❌ ERROR: Cannot get/create Mobile City company!')
        return
    
    print(f'✅ Mobile City company: {company.name} (ID: {company.id})')
    print()
    
    # 2. Tìm tất cả Pages không có company
    print('📌 Step 2: Finding Facebook Pages without company...')
    pages_without_company = FacebookPage.objects.filter(company__isnull=True)
    total_count = pages_without_company.count()
    
    print(f'Found {total_count} Facebook Pages without company')
    print()
    
    if total_count == 0:
        print('✅ All Facebook Pages already have company assigned!')
        print('Nothing to migrate.')
        return
    
    # 3. Hiển thị danh sách Pages sẽ migrate
    print('📋 Pages will be migrated:')
    print('-' * 80)
    for i, page in enumerate(pages_without_company, 1):
        print(f'{i}. {page.page_name} (ID: {page.page_id})')
        print(f'   Status: {page.status}, Active: {page.is_active}')
        print(f'   User: {page.user.username if page.user else "None"}')
        print()
    
    # 4. Confirm
    print('=' * 80)
    confirm = input('⚠️  Do you want to migrate these Pages to Mobile City company? (yes/no): ').strip().lower()
    
    if confirm not in ['yes', 'y']:
        print('❌ Migration cancelled.')
        return
    
    print()
    print('🔄 Starting migration...')
    print()
    
    # 5. Migrate
    success_count = 0
    error_count = 0
    
    for page in pages_without_company:
        try:
            # Check nếu đã có Page này trong Mobile City company
            existing = FacebookPage.objects.filter(
                company=company,
                page_id=page.page_id,
                is_active=True
            ).exclude(id=page.id).first()
            
            if existing:
                # Nếu đã có rồi, deactivate cái cũ
                print(f'⚠️  Page {page.page_name} (ID: {page.page_id}) already exists in Mobile City')
                print(f'   Deactivating duplicate: {page.id}')
                page.is_active = False
                page.save()
                print(f'   ✅ Deactivated duplicate')
            else:
                # Gán company mới
                page.company = company
                page.save()
                print(f'✅ Migrated: {page.page_name} (ID: {page.page_id})')
                success_count += 1
        except Exception as e:
            print(f'❌ Error migrating {page.page_name}: {str(e)}')
            error_count += 1
    
    # 6. Summary
    print()
    print('=' * 80)
    print('✅ MIGRATION COMPLETED!')
    print('=' * 80)
    print(f'Total Pages: {total_count}')
    print(f'Success: {success_count}')
    print(f'Errors: {error_count}')
    print(f'Deactivated (duplicates): {total_count - success_count - error_count}')
    print()
    
    # 7. Verify
    print('📊 Verification:')
    print('-' * 80)
    remaining = FacebookPage.objects.filter(company__isnull=True, is_active=True).count()
    mobilecity_pages = FacebookPage.objects.filter(company=company, is_active=True).count()
    
    print(f'Pages without company (active): {remaining}')
    print(f'Pages in Mobile City (active): {mobilecity_pages}')
    print()
    
    if remaining == 0:
        print('✅ SUCCESS! All active Facebook Pages now have company assigned!')
    else:
        print(f'⚠️  WARNING: Still {remaining} active Pages without company')


if __name__ == '__main__':
    migrate_facebook_pages()

