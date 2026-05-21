"""
Management command to create API token
Usage: python manage.py create_token <name>
"""
from django.core.management.base import BaseCommand
from core.models import ApiToken
from core.utils import generate_token


class Command(BaseCommand):
    help = 'Create a new API token'
    
    def add_arguments(self, parser):
        parser.add_argument('name', type=str, help='Token name/description')
        parser.add_argument(
            '--length',
            type=int,
            default=32,
            help='Token length (default: 32)'
        )
    
    def handle(self, *args, **options):
        name = options['name']
        length = options['length']
        
        # Generate token
        token = generate_token(length)
        
        # Create ApiToken
        api_token = ApiToken.objects.create(
            name=name,
            token=token,
            is_active=True
        )
        
        self.stdout.write(self.style.SUCCESS(f'\n✅ Token created successfully!\n'))
        self.stdout.write(f'Name: {api_token.name}')
        self.stdout.write(f'Token: {api_token.token}')
        self.stdout.write(f'ID: {api_token.id}\n')
        self.stdout.write(self.style.WARNING('⚠️  Save this token securely. You won\'t be able to see it again.\n'))
        
        # Show usage example
        self.stdout.write('Usage example:')
        self.stdout.write(f'curl -H "Authorization: Bearer {api_token.token}" http://localhost:8000/api/conversations\n')

