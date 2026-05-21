"""
Management command: Convert product_interest_list (text) -> SalesProductInterest records

Usage:
    python manage.py convert_product_interests              # Dry-run
    python manage.py convert_product_interests --apply      # Actually create records
    python manage.py convert_product_interests --apply --verbose
"""
from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from ...sales_models import SalesCustomer, SalesProductInterest
from ...product_models import Product


class Command(BaseCommand):
    help = 'Convert product_interest_list text items to SalesProductInterest records'

    def add_arguments(self, parser):
        parser.add_argument(
            '--apply',
            action='store_true',
            help='Actually create records (default is dry-run)',
        )
        parser.add_argument(
            '--verbose',
            action='store_true',
            help='Show detailed matching info',
        )
        parser.add_argument(
            '--customer-id',
            type=str,
            help='Only process a specific customer UUID',
        )

    def _print(self, msg, style=None):
        """Safe print that handles encoding issues on Windows."""
        try:
            if style:
                self.stdout.write(style(msg))
            else:
                self.stdout.write(msg)
        except UnicodeEncodeError:
            safe = msg.encode('ascii', errors='replace').decode('ascii')
            if style:
                self.stdout.write(style(safe))
            else:
                self.stdout.write(safe)

    def handle(self, *args, **options):
        apply = options['apply']
        verbose = options['verbose']
        customer_id = options.get('customer_id')

        mode = 'APPLY' if apply else 'DRY-RUN (use --apply to create)'
        self._print(f"\n{'=' * 60}")
        self._print(f"  Convert product_interest_list -> SalesProductInterest")
        self._print(f"  Mode: {mode}")
        self._print(f"{'=' * 60}\n")

        # Get all customers with non-empty product_interest_list
        qs = SalesCustomer.objects.exclude(
            product_interest_list=[]
        ).exclude(
            product_interest_list__isnull=True
        )
        if customer_id:
            qs = qs.filter(id=customer_id)

        # Pre-load all products for matching
        all_products = list(Product.objects.filter(is_active=True).values_list('id', 'base_name'))
        self._print(f"[PRODUCTS] Total in DB: {len(all_products)}")
        self._print(f"[CUSTOMERS] To process: {qs.count()}\n")

        stats = {
            'customers_processed': 0,
            'items_total': 0,
            'matched': 0,
            'already_exists': 0,
            'created': 0,
            'no_match': 0,
        }
        no_match_items = []

        for customer in qs.iterator():
            interest_list = customer.product_interest_list
            if not isinstance(interest_list, list) or not interest_list:
                continue

            stats['customers_processed'] += 1

            if verbose:
                self._print(f"\n[CUSTOMER] {customer.name or 'N/A'} ({customer.phone})")
                self._print(f"   product_interest_list: {interest_list}")

            # Get existing SalesProductInterest for this customer
            existing_product_ids = set(
                SalesProductInterest.objects.filter(
                    customer=customer
                ).values_list('product_id', flat=True)
            )

            for text in interest_list:
                if not text or not isinstance(text, str):
                    continue

                stats['items_total'] += 1
                text_clean = text.strip().lower()

                # Try to match Product
                matched_product = self._find_product(text_clean, all_products)

                if matched_product:
                    product_id, product_name = matched_product
                    stats['matched'] += 1

                    if product_id in existing_product_ids:
                        stats['already_exists'] += 1
                        if verbose:
                            self._print(f'   [EXISTS] "{text}" -> {product_name}')
                        continue

                    if verbose:
                        self._print(f'   [LINK] "{text}" -> {product_name}', self.style.SUCCESS)

                    if apply:
                        SalesProductInterest.objects.create(
                            customer=customer,
                            product_id=product_id,
                            config=None,
                            interest_level='interested',
                            original_text=text,
                            first_asked_at=customer.last_contact_at or customer.created_at,
                            last_asked_at=customer.last_contact_at or timezone.now(),
                        )
                        existing_product_ids.add(product_id)
                        stats['created'] += 1
                else:
                    stats['no_match'] += 1
                    no_match_items.append((customer.phone, text))
                    if verbose:
                        self._print(f'   [NO MATCH] "{text}"', self.style.WARNING)

        # Summary
        self._print(f"\n{'=' * 60}")
        self._print(f"RESULTS:")
        self._print(f"   Customers processed: {stats['customers_processed']}")
        self._print(f"   Total items:         {stats['items_total']}")
        self._print(f"   Matched:             {stats['matched']}", self.style.SUCCESS)
        self._print(f"   Already exists:      {stats['already_exists']}")
        if apply:
            self._print(f"   Created:             {stats['created']}", self.style.SUCCESS)
        else:
            self._print(f"   Will create:         {stats['matched'] - stats['already_exists']}")
        self._print(f"   No match:            {stats['no_match']}", self.style.WARNING)

        if no_match_items:
            self._print(f"\nNo-match list ({len(no_match_items)}):", self.style.WARNING)
            for phone, text in no_match_items[:30]:
                self._print(f'   {phone}: "{text}"')
            if len(no_match_items) > 30:
                self._print(f"   ... and {len(no_match_items) - 30} more")

        if not apply:
            self._print(
                f"\nThis was a DRY-RUN. Run again with --apply to create records.",
                self.style.NOTICE
            )

    def _find_product(self, text_lower, all_products):
        """
        Find best matching Product for text.
        
        Strategies:
        1. Exact match (base_name.lower() == text)
        2. Product name contains text
        3. Text contains product name
        4. Word-overlap matching
        """
        text_lower = text_lower.strip()
        
        # Strategy 1: Exact match
        for pid, pname in all_products:
            if pname.lower().strip() == text_lower:
                return (pid, pname)

        # Strategy 2: Product name contains text (text is subset)
        candidates = []
        for pid, pname in all_products:
            pname_lower = pname.lower()
            if text_lower in pname_lower:
                candidates.append((pid, pname, len(pname)))

        if candidates:
            # Pick shortest (most specific match)
            candidates.sort(key=lambda x: x[2])
            return (candidates[0][0], candidates[0][1])

        # Strategy 3: Text contains product name (product name is subset)
        candidates = []
        for pid, pname in all_products:
            pname_lower = pname.lower()
            if pname_lower in text_lower:
                candidates.append((pid, pname, len(pname)))

        if candidates:
            # Pick longest match (most specific)
            candidates.sort(key=lambda x: -x[2])
            return (candidates[0][0], candidates[0][1])

        # Strategy 4: Word overlap - at least 2 words must match
        text_words = set(text_lower.split())
        if len(text_words) >= 2:
            best_match = None
            best_overlap = 0
            for pid, pname in all_products:
                pname_words = set(pname.lower().split())
                overlap = len(text_words & pname_words)
                # Need at least 2 word overlap and > 50% of text words
                if overlap >= 2 and overlap > best_overlap and overlap >= len(text_words) * 0.5:
                    best_overlap = overlap
                    best_match = (pid, pname)
            if best_match:
                return best_match

        return None
