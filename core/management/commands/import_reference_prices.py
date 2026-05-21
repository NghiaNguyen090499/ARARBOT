"""
Import reference prices from CSV file into ReferencePrice table.

Usage:
    python manage.py import_reference_prices Gia_san_pham.csv
    python manage.py import_reference_prices Gia_san_pham.csv --clear  # Clear existing before import
"""
import csv
import re
from decimal import Decimal, InvalidOperation
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = 'Import reference prices from CSV (Brand, Model, ROM, Gia_theo_ROM)'

    def add_arguments(self, parser):
        parser.add_argument('csv_file', type=str, help='Path to CSV file')
        parser.add_argument(
            '--clear', action='store_true',
            help='Clear all existing ReferencePrice records before import'
        )
        parser.add_argument(
            '--verbose', action='store_true',
            help='Print detailed output'
        )

    def handle(self, *args, **options):
        from core.product_models import ReferencePrice

        csv_file = options['csv_file']
        clear = options['clear']
        verbose = options['verbose']

        if clear:
            deleted, _ = ReferencePrice.objects.all().delete()
            self.stdout.write(f"Cleared {deleted} existing records.")

        # Read CSV
        rows = []
        with open(csv_file, 'r', encoding='utf-8-sig') as f:
            reader = csv.DictReader(f)
            for row in reader:
                rows.append(row)

        self.stdout.write(f"Read {len(rows)} rows from {csv_file}")

        created = 0
        updated = 0
        skipped = 0
        errors = []

        for i, row in enumerate(rows, start=2):  # start=2 because row 1 is header
            brand = (row.get('Brand') or '').strip()
            model = (row.get('Model') or '').strip()
            rom = (row.get('ROM') or '').strip()
            price_text = (row.get('Gia_theo_ROM') or '').strip()

            if not model or not price_text:
                skipped += 1
                if verbose:
                    self.stdout.write(f"  Row {i}: SKIP (empty model/price)")
                continue

            # Parse price: "5.950.000 VND" -> 5950000
            price = self._parse_price(price_text)
            if price is None:
                errors.append(f"Row {i}: Cannot parse price '{price_text}' for {model}")
                skipped += 1
                continue

            # Upsert
            obj, is_created = ReferencePrice.objects.update_or_create(
                model_name=model,
                rom=rom,
                defaults={
                    'brand': brand,
                    'price': price,
                }
            )

            if is_created:
                created += 1
            else:
                updated += 1

            if verbose and i <= 10:
                self.stdout.write(
                    f"  {'NEW' if is_created else 'UPD'}: {model} {rom} = {price:,.0f}"
                )

        self.stdout.write(self.style.SUCCESS(
            f"\nDone! Created: {created}, Updated: {updated}, Skipped: {skipped}"
        ))
        if errors:
            self.stdout.write(self.style.WARNING(f"Errors ({len(errors)}):"))
            for e in errors[:20]:
                self.stdout.write(f"  {e}")

        total = ReferencePrice.objects.count()
        brands = ReferencePrice.objects.values('brand').distinct().count()
        self.stdout.write(f"\nTotal in DB: {total} prices, {brands} brands")

    @staticmethod
    def _parse_price(text):
        """Parse Vietnamese price format: '5.950.000 VND' -> 5950000"""
        # Remove 'VND', spaces, and dots
        cleaned = text.replace('VND', '').replace('VNĐ', '').strip()
        cleaned = cleaned.replace('.', '').replace(',', '')
        try:
            return Decimal(cleaned)
        except (InvalidOperation, ValueError):
            return None
