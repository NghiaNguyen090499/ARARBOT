"""
Django management command to get OAuth URL for Zalo OA
Usage: python manage.py get_oauth_url --oa-id <oa_id>
"""
from django.core.management.base import BaseCommand
from core.zalo_models import ZaloOfficialAccount
from django.conf import settings


class Command(BaseCommand):
    help = 'Get OAuth URL for Zalo OA to reconnect'

    def add_arguments(self, parser):
        parser.add_argument(
            '--oa-id',
            type=str,
            help='Zalo OA ID to get OAuth URL for'
        )

    def handle(self, *args, **options):
        oa_id = options['oa_id']

        if not oa_id:
            # List all OAs
            oas = ZaloOfficialAccount.objects.all()
            if not oas.exists():
                self.stdout.write(self.style.ERROR('❌ No Zalo OA found in database.'))
                return

            self.stdout.write(self.style.SUCCESS('📱 Available Zalo OAs:'))
            for oa in oas:
                self.stdout.write(f"  - {oa.oa_name} (ID: {oa.oa_id})")
            self.stdout.write('')
            self.stdout.write(self.style.WARNING('💡 Use --oa-id <oa_id> to get OAuth URL for specific OA'))
            return

        try:
            oa = ZaloOfficialAccount.objects.get(oa_id=oa_id)
        except ZaloOfficialAccount.DoesNotExist:
            self.stdout.write(self.style.ERROR(f'❌ Zalo OA with ID {oa_id} not found.'))
            return

        if not oa.app_id or not oa.app_secret:
            self.stdout.write(self.style.ERROR(f'❌ OA {oa.oa_name} ({oa_id}) does not have app_id or app_secret.'))
            self.stdout.write(self.style.WARNING('💡 Please set app_id and app_secret in Django Admin first.'))
            return

        # Get domain from settings
        domain = None
        if settings.ALLOWED_HOSTS:
            # Prefer production domain
            production_domains = ['chat.mobilecity.vn', 'www.chat.mobilecity.vn']
            for prod_domain in production_domains:
                if prod_domain in settings.ALLOWED_HOSTS:
                    domain = prod_domain
                    break
            
            if not domain:
                # Use first non-localhost domain
                for host in settings.ALLOWED_HOSTS:
                    if host != '*' and host not in ['localhost', '127.0.0.1']:
                        domain = host
                        break

        if not domain:
            domain = 'localhost:8000'
            protocol = 'http'
        else:
            protocol = 'https'

        oauth_url = f"{protocol}://{domain}/zalo/oauth/start/?app_id={oa.app_id}"

        self.stdout.write('')
        self.stdout.write(self.style.SUCCESS('🔗 OAuth URL for Zalo OA:'))
        self.stdout.write('')
        self.stdout.write(f"  OA: {oa.oa_name}")
        self.stdout.write(f"  OA ID: {oa.oa_id}")
        self.stdout.write('')
        self.stdout.write(self.style.SUCCESS('📋 OAuth URL:'))
        self.stdout.write(f"  {oauth_url}")
        self.stdout.write('')
        self.stdout.write(self.style.WARNING('💡 Steps:'))
        self.stdout.write('  1. Copy the OAuth URL above')
        self.stdout.write('  2. Open it in your browser')
        self.stdout.write('  3. Scan QR code or click link to authorize')
        self.stdout.write('  4. Select the OA to connect')
        self.stdout.write('  5. Wait for redirect to callback URL')
        self.stdout.write('')
        self.stdout.write(self.style.SUCCESS('✅ After connecting, check token status:'))
        self.stdout.write(f"  python manage.py check_token_status --oa-id {oa_id}")
        self.stdout.write('')

