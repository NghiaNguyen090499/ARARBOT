"""
Management command để đồng bộ products_list sang CustomerProductInterest

Usage:
    python manage.py sync_customer_products --dry-run   # Preview
    python manage.py sync_customer_products             # Thực hiện đồng bộ
    python manage.py sync_customer_products --force     # Xóa interests cũ và tạo mới
"""
import logging
from django.core.management.base import BaseCommand
from django.db import transaction

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Sync products_list to CustomerProductInterest'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Preview changes without actually syncing',
        )
        parser.add_argument(
            '--force',
            action='store_true',
            help='Delete existing interests and recreate from products_list',
        )
        parser.add_argument(
            '--customer-id',
            type=str,
            help='Sync only specific customer by ID',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        force = options['force']
        customer_id = options.get('customer_id')

        self.stdout.write(self.style.NOTICE('=' * 60))
        self.stdout.write(self.style.NOTICE('Sync products_list -> CustomerProductInterest'))
        self.stdout.write(self.style.NOTICE('=' * 60))
        
        if dry_run:
            self.stdout.write(self.style.WARNING('[DRY RUN MODE] No changes will be made'))
        
        if force:
            self.stdout.write(self.style.WARNING('[FORCE MODE] Will delete existing interests'))
        
        from core.models import Customer
        from core.product_models import Product, ProductConfig, CustomerProductInterest
        from core.product_sync_service import get_matcher, sync_customer_products
        
        # Stats
        self.stdout.write(f'\n[INFO] Current state:')
        self.stdout.write(f'  - Products: {Product.objects.count()}')
        self.stdout.write(f'  - ProductConfigs: {ProductConfig.objects.count()}')
        self.stdout.write(f'  - CustomerProductInterests: {CustomerProductInterest.objects.count()}')
        
        # Get customers to process
        if customer_id:
            try:
                customers = Customer.objects.filter(id=customer_id)
                if not customers.exists():
                    self.stdout.write(self.style.ERROR(f'Customer not found: {customer_id}'))
                    return
            except Exception as e:
                self.stdout.write(self.style.ERROR(f'Invalid customer ID: {e}'))
                return
        else:
            customers = Customer.objects.exclude(products_list=[]).exclude(products_list__isnull=True)
        
        self.stdout.write(f'  - Customers with products_list: {customers.count()}')
        
        if dry_run:
            # Preview mode
            self.stdout.write(self.style.NOTICE('\n[PREVIEW] Sample matches:'))
            matcher = get_matcher()
            
            sample_count = 0
            for customer in customers[:10]:  # Show first 10 customers
                self.stdout.write(f'\n  Customer: {customer}')
                for product_name in customer.products_list[:5]:  # Show first 5 products
                    product, config, score = matcher.match_product(product_name)
                    if product:
                        self.stdout.write(
                            f'    "{product_name}" -> {product.base_name} (score: {score:.2f})'
                        )
                    else:
                        self.stdout.write(
                            self.style.WARNING(f'    "{product_name}" -> NO MATCH')
                        )
                    sample_count += 1
                    if sample_count >= 20:
                        break
                if sample_count >= 20:
                    break
            
            self.stdout.write(self.style.SUCCESS('\n[DRY RUN] Would sync all customers shown above'))
            return
        
        # Actual sync
        self.stdout.write(self.style.NOTICE('\n[SYNC] Processing customers...'))
        
        total_customers = 0
        total_interests = 0
        no_match_count = 0
        
        with transaction.atomic():
            for customer in customers:
                interests_created = sync_customer_products(customer, force_update=force)
                total_customers += 1
                total_interests += interests_created
                
                if interests_created == 0 and customer.products_list:
                    no_match_count += 1
                
                # Progress update every 100 customers
                if total_customers % 100 == 0:
                    self.stdout.write(f'  Processed {total_customers} customers...')
        
        # Final stats
        self.stdout.write(self.style.NOTICE('\n[RESULT] After sync:'))
        self.stdout.write(f'  - Customers processed: {total_customers}')
        self.stdout.write(f'  - Interests created: {total_interests}')
        self.stdout.write(f'  - Customers with no matches: {no_match_count}')
        self.stdout.write(f'  - Total CustomerProductInterests: {CustomerProductInterest.objects.count()}')
        
        self.stdout.write(self.style.SUCCESS('\n[DONE] Sync completed!'))
