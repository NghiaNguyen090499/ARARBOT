"""
Django management command để kiểm tra sản phẩm có tên chứa dấu phẩy
Usage: python manage.py check_product_comma
"""
from django.core.management.base import BaseCommand
from chatdash.core.product_models import Product


class Command(BaseCommand):
    help = 'Kiểm tra sản phẩm có tên chứa dấu phẩy'

    def add_arguments(self, parser):
        parser.add_argument(
            '--fix',
            action='store_true',
            help='Tự động thay thế dấu phẩy bằng khoảng trắng',
        )

    def handle(self, *args, **options):
        self.stdout.write(self.style.WARNING('Đang tìm kiếm sản phẩm có tên chứa dấu phẩy...'))
        
        # Tìm tất cả sản phẩm có tên chứa dấu phẩy
        products_with_comma = Product.objects.filter(base_name__contains=',')
        
        count = products_with_comma.count()
        
        if count == 0:
            self.stdout.write(self.style.SUCCESS('✓ Không tìm thấy sản phẩm nào có tên chứa dấu phẩy!'))
            return
        
        self.stdout.write(self.style.WARNING(f'\nTìm thấy {count} sản phẩm có tên chứa dấu phẩy:\n'))
        self.stdout.write('-' * 80)
        
        for idx, product in enumerate(products_with_comma, 1):
            self.stdout.write(f'{idx}. ID: {product.id}')
            self.stdout.write(f'   Tên: {product.base_name}')
            self.stdout.write(f'   Brand: {product.brand}')
            self.stdout.write(f'   Active: {product.is_active}')
            self.stdout.write(f'   Created: {product.created_at}')
            
            # Đếm số lượng dấu phẩy
            comma_count = product.base_name.count(',')
            self.stdout.write(self.style.ERROR(f'   >>> Số dấu phẩy: {comma_count}'))
            self.stdout.write('-' * 80)
        
        # Nếu có flag --fix, tự động sửa
        if options['fix']:
            self.stdout.write(self.style.WARNING('\n⚠ Đang thực hiện sửa lỗi...'))
            
            fixed_count = 0
            for product in products_with_comma:
                old_name = product.base_name
                # Thay thế dấu phẩy bằng khoảng trắng
                new_name = old_name.replace(',', ' ')
                # Loại bỏ khoảng trắng dư thừa
                new_name = ' '.join(new_name.split())
                
                product.base_name = new_name
                product.save()
                
                self.stdout.write(f'  - Đổi: "{old_name}" → "{new_name}"')
                fixed_count += 1
            
            self.stdout.write(self.style.SUCCESS(f'\n✓ Đã sửa {fixed_count} sản phẩm!'))
        else:
            self.stdout.write(
                self.style.WARNING(
                    '\nĐể tự động thay thế dấu phẩy, chạy lại với flag --fix:\n'
                    'python manage.py check_product_comma --fix'
                )
            )
