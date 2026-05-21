"""
Product Sync Service - Đồng bộ products_list với CustomerProductInterest

Cung cấp các hàm để:
1. Match tên sản phẩm với Product trong database
2. Tạo CustomerProductInterest từ products_list
3. Đồng bộ realtime khi Customer được cập nhật
"""
import logging
import re
from typing import Optional, List, Tuple

from core.product_utils import normalize_product_name, tokenize_product_name, token_similarity

logger = logging.getLogger(__name__)


class ProductMatcher:
    """
    Service class để match tên sản phẩm với Product trong database
    """
    
    def __init__(self):
        self._product_cache = None
        self._config_cache = None
        self._config_sku_cache = None
    
    def _load_cache(self):
        """Load cache sản phẩm nếu chưa load"""
        if self._product_cache is None or self._config_cache is None or self._config_sku_cache is None:
            from core.product_models import Product, ProductConfig
        
            self._product_cache = {}
            for p in Product.objects.filter(is_active=True):
                key = normalize_product_name(p.base_name, mode="base")
                if key:
                    self._product_cache[key] = p
        
            self._config_cache = {}
            self._config_sku_cache = {}
            for c in ProductConfig.objects.select_related('product').filter(is_available=True):
                config_key = normalize_product_name(c.ten_san_pham, mode="full")
                if config_key:
                    self._config_cache[config_key] = c
                if c.ma_hang_hoa:
                    sku_key = self._normalize_sku(c.ma_hang_hoa)
                    if sku_key:
                        self._config_sku_cache[sku_key] = c
        
            logger.info(f"ProductMatcher: Loaded {len(self._product_cache)} products, {len(self._config_cache)} configs")
    
    def _normalize_name(self, name: str, mode: str = "full") -> str:
        """Normalize product name for matching."""
        return normalize_product_name(name, mode=mode)

    def _tokenize(self, name: str, mode: str = "full") -> List[str]:
        """Tokenize product name for matching."""
        return tokenize_product_name(name, mode=mode)

    def _normalize_sku(self, sku: str) -> str:
        """Normalize SKU for exact match."""
        if not sku:
            return ''
        return re.sub(r'[^a-z0-9]', '', str(sku).lower())

    def match_product(self, product_name: str) -> Tuple[Optional['Product'], Optional['ProductConfig'], float]:
        """Match product and config by name or SKU."""
        self._load_cache()
        
        if not product_name:
            return None, None, 0.0
        
        normalized_full = self._normalize_name(product_name, mode='full')
        normalized_base = self._normalize_name(product_name, mode='base')
        sku_key = self._normalize_sku(product_name)
        
        if sku_key and re.search(r"[a-z]", sku_key) and re.search(r"\d", sku_key) and sku_key in self._config_sku_cache:
            config = self._config_sku_cache[sku_key]
            return config.product, config, 1.0
        
        if normalized_full in self._config_cache:
            config = self._config_cache[normalized_full]
            return config.product, config, 1.0
        
        if normalized_base in self._product_cache:
            return self._product_cache[normalized_base], None, 1.0
        
        tokens_base = self._tokenize(product_name, mode='base')
        tokens_full = self._tokenize(product_name, mode='full')
        
        best_match = None
        best_config = None
        best_score = 0.0
        
        for name, product in self._product_cache.items():
            score = self._calculate_match_score(tokens_base, name)
            if score > best_score:
                best_score = score
                best_match = product
                best_config = None
        
        for name, config in self._config_cache.items():
            score = self._calculate_match_score(tokens_full, name)
            if score > best_score:
                best_score = score
                best_match = config.product
                best_config = config
        
        if best_score >= 0.6:
            return best_match, best_config, best_score
        
        return None, None, 0.0

    def _calculate_match_score(self, query_tokens: List[str], target_name: str) -> float:
        """Score token overlap between query tokens and target name."""
        if not query_tokens or not target_name:
            return 0.0
        return token_similarity(query_tokens, target_name.split())

    def clear_cache(self):
        """Xóa cache để reload data mới"""
        self._product_cache = None
        self._config_cache = None
        self._config_sku_cache = None


# Global matcher instance
_matcher = None

def get_matcher() -> ProductMatcher:
    """Get global ProductMatcher instance"""
    global _matcher
    if _matcher is None:
        _matcher = ProductMatcher()
    return _matcher


def sync_customer_products(customer, force_update: bool = False) -> int:
    """
    Đồng bộ products_list của Customer sang CustomerProductInterest
    
    Args:
        customer: Customer instance
        force_update: True để xóa interests cũ và tạo mới
        
    Returns:
        Số lượng interests được tạo/cập nhật
    """
    from core.product_models import CustomerProductInterest
    
    if not customer.products_list:
        return 0
    
    matcher = get_matcher()
    created_count = 0
    
    # Xóa interests cũ nếu force_update
    if force_update:
        CustomerProductInterest.objects.filter(customer=customer).delete()
    
    # Lấy danh sách products đã có interest
    existing_product_ids = set(
        CustomerProductInterest.objects.filter(customer=customer)
        .values_list('product_id', flat=True)
    )
    
    # Duyệt qua products_list
    for product_name in customer.products_list:
        if not product_name or not isinstance(product_name, str):
            continue
        
        # Match với Product
        product, config, score = matcher.match_product(product_name)
        
        if product and product.id not in existing_product_ids:
            # Xác định interest_level dựa vào score
            if score >= 0.9:
                interest_level = 'interested'
            elif score >= 0.7:
                interest_level = 'browsing'
            else:
                interest_level = 'browsing'
            
            # Tạo CustomerProductInterest
            try:
                CustomerProductInterest.objects.create(
                    customer=customer,
                    product=product,
                    config_interested=config,
                    interest_level=interest_level,
                    notes=f'Auto-synced from products_list: "{product_name}" (score: {score:.2f})'
                )
                existing_product_ids.add(product.id)
                created_count += 1
            except Exception as e:
                logger.warning(f'Failed to create interest for {customer} -> {product}: {e}')
    
    return created_count


def sync_all_customers(force_update: bool = False) -> Tuple[int, int]:
    """
    Đồng bộ products_list của tất cả Customer
    
    Args:
        force_update: True để xóa interests cũ và tạo mới
        
    Returns:
        Tuple of (customers_processed, interests_created)
    """
    from core.models import Customer
    
    customers = Customer.objects.exclude(products_list=[]).exclude(products_list__isnull=True)
    
    total_customers = 0
    total_interests = 0
    
    for customer in customers:
        interests = sync_customer_products(customer, force_update)
        total_customers += 1
        total_interests += interests
    
    return total_customers, total_interests
