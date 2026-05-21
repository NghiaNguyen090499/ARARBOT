"""
Management command để IMPORT dữ liệu Product từ JSON file vào core app

Chạy trên Linux (hoặc bất kỳ server nào):
    python manage.py import_products_from_json products_export.json
    python manage.py import_products_from_json products_export.json --clear
    python manage.py import_products_from_json products_export.json --dry-run
"""
import json
import logging
from datetime import datetime
from pathlib import Path

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from dateutil.parser import parse as parse_datetime

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Import Product data from JSON file to core app'

    def add_arguments(self, parser):
        parser.add_argument(
            'input_file',
            type=str,
            help='Input JSON file path',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Preview changes without actually importing',
        )
        parser.add_argument(
            '--clear',
            action='store_true',
            help='Clear existing core Product data before importing',
        )

    def handle(self, *args, **options):
        input_file = options['input_file']
        dry_run = options['dry_run']
        clear = options['clear']

        self.stdout.write(self.style.NOTICE('=' * 60))
        self.stdout.write(self.style.NOTICE('Import Products to core app'))
        self.stdout.write(self.style.NOTICE('=' * 60))
        
        if dry_run:
            self.stdout.write(self.style.WARNING('[DRY RUN MODE] No changes will be made'))

        # Check file exists
        input_path = Path(input_file)
        if not input_path.exists():
            self.stdout.write(self.style.ERROR(f'File not found: {input_file}'))
            return

        # Load JSON
        self.stdout.write(f'\n[STEP 1] Loading {input_file}...')
        with open(input_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        
        # Validate structure
        if 'products' not in data or 'product_configs' not in data or 'product_specs' not in data:
            self.stdout.write(self.style.ERROR('Invalid JSON structure'))
            return

        products_data = data['products']
        configs_data = data['product_configs']
        specs_data = data['product_specs']
        
        export_info = data.get('export_info', {})
        self.stdout.write(f'  Exported at: {export_info.get("exported_at", "unknown")}')
        self.stdout.write(f'  Source: {export_info.get("source", "unknown")}')
        self.stdout.write(f'\n  - Products: {len(products_data)}')
        self.stdout.write(f'  - ProductConfigs: {len(configs_data)}')
        self.stdout.write(f'  - ProductSpecs: {len(specs_data)}')

        if dry_run:
            self.stdout.write(self.style.SUCCESS('\n[DRY RUN] Would import the above data'))
            return

        # Import models
        from core.product_models import (
            Product as CoreProduct,
            ProductConfig as CoreProductConfig,
            ProductSpec as CoreProductSpec,
        )

        # Current stats
        self.stdout.write(f'\n[INFO] core app (before):')
        self.stdout.write(f'  - Products: {CoreProduct.objects.count()}')
        self.stdout.write(f'  - ProductConfigs: {CoreProductConfig.objects.count()}')
        self.stdout.write(f'  - ProductSpecs: {CoreProductSpec.objects.count()}')

        # Clear if requested
        if clear:
            self.stdout.write(self.style.WARNING('\n[CLEAR] Deleting existing data...'))
            CoreProductSpec.objects.all().delete()
            CoreProductConfig.objects.all().delete()
            CoreProduct.objects.all().delete()
            self.stdout.write('  Cleared!')

        # Import Products
        self.stdout.write(self.style.NOTICE('\n[STEP 2] Importing Products...'))
        product_mapping = {}  # old_id -> new_product
        products_created = 0
        products_updated = 0
        
        with transaction.atomic():
            for p_data in products_data:
                brand = self._extract_brand(p_data['base_name'])
                
                core_product, created = CoreProduct.objects.update_or_create(
                    base_name=p_data['base_name'],
                    defaults={
                        'brand': brand,
                        'url': p_data.get('url') or '',
                        'image_urls': p_data.get('image_urls'),
                        'fetched_at': self._parse_dt(p_data.get('fetched_at')),
                        'is_active': True,
                    }
                )
                
                product_mapping[p_data['id']] = core_product
                
                if created:
                    products_created += 1
                else:
                    products_updated += 1
        
        self.stdout.write(f'  Created: {products_created}, Updated: {products_updated}')

        # Import ProductConfigs
        self.stdout.write(self.style.NOTICE('\n[STEP 3] Importing ProductConfigs...'))
        configs_created = 0
        configs_updated = 0
        configs_skipped = 0
        
        with transaction.atomic():
            for c_data in configs_data:
                core_product = product_mapping.get(c_data.get('product_id'))
                
                try:
                    core_config, created = CoreProductConfig.objects.update_or_create(
                        ten_san_pham=c_data['ten_san_pham'],
                        defaults={
                            'product': core_product,
                            'cau_hinh': c_data.get('cau_hinh') or '',
                            'is_available': True,
                        }
                    )
                    
                    if created:
                        configs_created += 1
                    else:
                        configs_updated += 1
                except Exception as e:
                    configs_skipped += 1
                    logger.warning(f'Skipped config: {e}')
        
        self.stdout.write(f'  Created: {configs_created}, Updated: {configs_updated}, Skipped: {configs_skipped}')

        # Import ProductSpecs
        self.stdout.write(self.style.NOTICE('\n[STEP 4] Importing ProductSpecs...'))
        specs_created = 0
        specs_updated = 0
        specs_skipped = 0
        
        with transaction.atomic():
            for s_data in specs_data:
                core_product = product_mapping.get(s_data.get('product_id'))
                
                if not core_product:
                    specs_skipped += 1
                    continue
                
                try:
                    core_spec, created = CoreProductSpec.objects.update_or_create(
                        product=core_product,
                        defaults={
                            'man_hinh': s_data.get('man_hinh') or '',
                            'chip': s_data.get('chip') or '',
                            'ram': s_data.get('ram') or '',
                            'rom_specs': s_data.get('rom_specs') or '',
                            'camera_truoc': s_data.get('camera_truoc') or '',
                            'camera_sau': s_data.get('camera_sau') or '',
                            'pin': s_data.get('pin') or '',
                            'chip_ranking': s_data.get('chip_ranking') or '',
                            'camera_ranking': s_data.get('camera_ranking'),
                        }
                    )
                    
                    if created:
                        specs_created += 1
                    else:
                        specs_updated += 1
                except Exception as e:
                    specs_skipped += 1
                    logger.warning(f'Skipped spec: {e}')
        
        self.stdout.write(f'  Created: {specs_created}, Updated: {specs_updated}, Skipped: {specs_skipped}')

        # Final stats
        self.stdout.write(self.style.NOTICE('\n[RESULT] core app (after):'))
        self.stdout.write(f'  - Products: {CoreProduct.objects.count()}')
        self.stdout.write(f'  - ProductConfigs: {CoreProductConfig.objects.count()}')
        self.stdout.write(f'  - ProductSpecs: {CoreProductSpec.objects.count()}')
        
        self.stdout.write(self.style.SUCCESS('\n[DONE] Import completed successfully!'))

    def _parse_dt(self, dt_str):
        """Parse datetime string to datetime object"""
        if not dt_str:
            return None
        try:
            return parse_datetime(dt_str)
        except Exception:
            return None

    def _extract_brand(self, product_name):
        """Extract brand from product name"""
        if not product_name:
            return ''
        
        name_lower = product_name.lower().strip()
        
        brand_map = [
            ('iphone', 'Apple'),
            ('ipad', 'Apple'),
            ('macbook', 'Apple'),
            ('airpod', 'Apple'),
            ('apple watch', 'Apple'),
            ('samsung', 'Samsung'),
            ('galaxy', 'Samsung'),
            ('xiaomi', 'Xiaomi'),
            ('redmi', 'Xiaomi'),
            ('poco', 'Xiaomi'),
            ('oppo', 'OPPO'),
            ('realme', 'Realme'),
            ('vivo', 'Vivo'),
            ('huawei', 'Huawei'),
            ('honor', 'Honor'),
            ('oneplus', 'OnePlus'),
            ('google pixel', 'Google'),
            ('pixel', 'Google'),
            ('sony', 'Sony'),
            ('lg', 'LG'),
            ('nokia', 'Nokia'),
            ('motorola', 'Motorola'),
            ('asus', 'ASUS'),
            ('rog phone', 'ASUS'),
            ('nubia', 'Nubia'),
            ('red magic', 'Nubia'),
            ('tecno', 'Tecno'),
            ('infinix', 'Infinix'),
            ('vsmart', 'VinSmart'),
            ('bphone', 'BKAV'),
        ]
        
        for keyword, brand in brand_map:
            if keyword in name_lower:
                return brand
        
        return ''
