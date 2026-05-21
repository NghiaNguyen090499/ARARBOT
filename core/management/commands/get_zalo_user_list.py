"""
Management command to get list of Zalo users from OA
"""
from django.core.management.base import BaseCommand
from core.zalo_models import ZaloOfficialAccount
import requests
import json
import logging

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Lấy danh sách người dùng từ Zalo OA'

    def add_arguments(self, parser):
        parser.add_argument(
            '--oa-id',
            type=str,
            help='OA ID (nếu không có sẽ lấy OA đầu tiên)',
        )
        parser.add_argument(
            '--offset',
            type=int,
            default=0,
            help='Offset (mặc định: 0)',
        )
        parser.add_argument(
            '--count',
            type=int,
            default=15,
            help='Số lượng user (mặc định: 15, tối đa: 50)',
        )
        parser.add_argument(
            '--is-follower',
            type=str,
            default='true',
            choices=['true', 'false'],
            help='Chỉ lấy user đang follow OA (mặc định: true)',
        )
        parser.add_argument(
            '--period',
            type=str,
            default='TODAY',
            choices=['TODAY', 'YESTERDAY', 'L7D', 'L30D'],
            help='Khoảng thời gian tương tác (mặc định: TODAY)',
        )
        parser.add_argument(
            '--tag-name',
            type=str,
            default='',
            help='Lọc theo tag name (tùy chọn)',
        )

    def handle(self, *args, **options):
        oa_id = options.get('oa_id')
        offset = options.get('offset', 0)
        count = min(options.get('count', 15), 50)  # Max 50
        is_follower = options.get('is_follower', 'true')
        period = options.get('period', 'TODAY')
        tag_name = options.get('tag_name', '')
        
        # Get OA
        if oa_id:
            try:
                oa = ZaloOfficialAccount.objects.get(oa_id=oa_id, is_active=True)
            except ZaloOfficialAccount.DoesNotExist:
                self.stdout.write(self.style.ERROR(f'❌ OA {oa_id} not found'))
                return
        else:
            oa = ZaloOfficialAccount.objects.filter(is_active=True).first()
            if not oa:
                self.stdout.write(self.style.ERROR('❌ No active OA found'))
                return
        
        self.stdout.write(f'📋 Getting user list from OA: {oa.oa_name} ({oa.oa_id})')
        
        # Get access token
        token = oa.get_valid_token()
        if not token:
            self.stdout.write(self.style.ERROR('❌ No valid access token'))
            return
        
        # Prepare request data
        data_params = {
            'offset': offset,
            'count': count,
            'is_follower': is_follower,
            'last_interaction_period': period,
        }
        
        if tag_name:
            data_params['tag_name'] = tag_name
        
        self.stdout.write(f'🔍 Request params: {json.dumps(data_params, ensure_ascii=False)}')
        
        try:
            # ✅ Zalo API V3 - Truy xuất danh sách người dùng
            # URL: https://openapi.zalo.me/v3.0/oa/user/getlist
            # Method: GET
            # Params: data (JSON string với offset, count, is_follower, last_interaction_period)
            # Headers: access_token
            
            self.stdout.write(f'🔍 Calling Zalo API V3: /v3.0/oa/user/getlist')
            
            response = requests.get(
                'https://openapi.zalo.me/v3.0/oa/user/getlist',
                params={'data': json.dumps(data_params)},
                headers={'access_token': token},
                timeout=10
            )
            
            self.stdout.write(f'📡 Response status: {response.status_code}')
            
            if response.status_code == 200:
                data = response.json()
                
                if data.get('error') == 0:
                    result_data = data.get('data', {})
                    total = result_data.get('total', 0)
                    users = result_data.get('users', [])
                    
                    self.stdout.write(self.style.SUCCESS(
                        f'\n✅ Success! Total users: {total}, Returned: {len(users)}'
                    ))
                    
                    self.stdout.write(f'\n📊 Summary:')
                    self.stdout.write(f'   - Total: {total}')
                    self.stdout.write(f'   - Count: {result_data.get("count", 0)}')
                    self.stdout.write(f'   - Offset: {result_data.get("offset", 0)}')
                    
                    if users:
                        self.stdout.write(f'\n👥 User IDs ({len(users)}):')
                        for i, user in enumerate(users, 1):
                            user_id = user.get('user_id', 'N/A')
                            self.stdout.write(f'   {i}. {user_id}')
                    else:
                        self.stdout.write(self.style.WARNING('\n⚠️  No users found'))
                    
                    return data
                else:
                    error_msg = data.get('message', 'Unknown error')
                    error_code = data.get('error', 'N/A')
                    self.stdout.write(self.style.ERROR(
                        f'\n❌ API Error: {error_msg} (code: {error_code})'
                    ))
                    self.stdout.write(f'Response: {json.dumps(data, ensure_ascii=False, indent=2)}')
                    return None
            else:
                self.stdout.write(self.style.ERROR(
                    f'\n❌ HTTP Error: {response.status_code}'
                ))
                try:
                    error_data = response.json()
                    self.stdout.write(f'Response: {json.dumps(error_data, ensure_ascii=False, indent=2)}')
                except:
                    self.stdout.write(f'Response: {response.text[:200]}')
                return None
                
        except Exception as e:
            self.stdout.write(self.style.ERROR(f'\n❌ Exception: {str(e)}'))
            import traceback
            self.stdout.write(traceback.format_exc())
            return None

