"""
Product matching utilities with fuzzy search
Hỗ trợ tìm sản phẩm linh hoạt, bỏ qua lỗi dấu phẩy, khoảng trắng
"""
import re
import unicodedata
from difflib import SequenceMatcher


NOISE_TOKENS = {
    "chinh", "hang", "xach", "tay",
    "likenew", "like", "new", "used", "cu", "moi",
    "seal", "sealed", "fullbox", "box",
    "bh", "bao", "hanh", "baohanh",
    "tra", "gop", "tragop",
    "khuyen", "mai", "km", "qua", "tang",
    "nguyen", "tem", "vat",
}

COLOR_TOKENS = {
    "den", "trang", "bac", "vang", "xanh", "do", "hong", "tim", "xam",
    "black", "white", "silver", "gold", "pink", "blue", "red", "green", "purple",
    "gray", "graphite", "midnight", "starlight", "titan", "titanium", "space",
}

UNIT_ALIASES = {
    "g": "gb",
    "t": "tb",
    "m": "mb",
}

UNIT_TOKENS = {"gb", "tb", "mb", "g", "t", "m"}

TOKEN_ALIASES = {
    "ip": "iphone",
    "iph": "iphone",
    "ss": "samsung",
    "sam": "samsung",
    "sg": "samsung",
    "mi": "xiaomi",
    "redmi": "xiaomi",
}

SUFFIX_EXPANSIONS = ("max", "ultra", "plus", "mini", "pro")


def _strip_accents(text):
    if not text:
        return ""
    text = text.replace("đ", "d").replace("Đ", "D")
    return "".join(
        char
        for char in unicodedata.normalize("NFKD", text)
        if not unicodedata.combining(char)
    )


def _normalize_text(name):
    if not name:
        return ""
    text = str(name).lower()
    text = _strip_accents(text)

    text = re.sub(r"\b\d{1,3}\s*%", " ", text)
    text = text.replace("+", " plus ")
    text = re.sub(r"[()\[\]{}]", " ", text)
    text = re.sub(r"[\/,.;:!?\"'`~@#$^&*_=-]", " ", text)

    text = re.sub(r"\bpro\s*max\b", "pro max", text)
    text = re.sub(r"\bpro\s*plus\b", "pro plus", text)
    text = re.sub(r"\bpromax\b", "pro max", text)
    text = re.sub(r"\bproplus\b", "pro plus", text)

    text = re.sub(r"\b(\d+)\s*(gb|g|tb|t|mb|m)\b", r"\1\2", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _dedupe_tokens(tokens):
    seen = set()
    deduped = []
    for token in tokens:
        if token in seen:
            continue
        seen.add(token)
        deduped.append(token)
    return deduped


def _is_memory_token(token):
    match = re.match(r"^(\d+)(gb|tb|mb|g|t|m)$", token)
    if not match:
        return False
    number, unit = match.groups()
    if unit in {"g", "t", "m"} and len(number) < 2:
        return False
    return True


def tokenize_product_name(name, mode="full"):
    normalized = _normalize_text(name)
    if not normalized:
        return []

    raw_tokens = normalized.split()
    expanded = []

    for token in raw_tokens:
        expanded.append(token)

        alias = TOKEN_ALIASES.get(token)
        if alias:
            expanded.append(alias)

        for suffix in SUFFIX_EXPANSIONS:
            if token.endswith(suffix) and token != suffix:
                prefix = token[: -len(suffix)]
                if prefix:
                    expanded.append(prefix)
                    expanded.append(suffix)

        if re.search(r"[a-z]", token) and re.search(r"\d", token):
            network_match = re.match(r"^(\d+)g$", token)
            if not (network_match and len(network_match.group(1)) < 2):
                if not (mode == "base" and _is_memory_token(token)):
                    parts = re.findall(r"[a-z]+|\d+", token)
                    if len(parts) > 1:
                        expanded.extend(parts)

        unit_match = re.match(r"^(\d+)(gb|tb|mb|g|t|m)$", token)
        if unit_match and _is_memory_token(token):
            if mode != "base":
                expanded.append(unit_match.group(1))
                unit = UNIT_ALIASES.get(unit_match.group(2), unit_match.group(2))
                expanded.append(unit)

    filtered = []
    for token in expanded:
        if not token:
            continue
        if token in NOISE_TOKENS:
            continue
        if mode == "base":
            if token in COLOR_TOKENS:
                continue
            if token in UNIT_TOKENS:
                continue
            if _is_memory_token(token):
                continue
        filtered.append(token)

    return _dedupe_tokens(filtered)


def normalize_product_name(name, mode="full"):
    """
    Chuẩn hóa tên sản phẩm để so sánh
    - Loại bỏ dấu phẩy
    - Loại bỏ khoảng trắng thừa
    - Chuyển về lowercase
    """
    return " ".join(tokenize_product_name(name, mode=mode))


def _token_similarity(tokens1, tokens2):
    if not tokens1 or not tokens2:
        return 0.0

    set1 = set(tokens1)
    set2 = set(tokens2)
    if not set1 or not set2:
        return 0.0

    intersection = len(set1.intersection(set2))
    if intersection == 0:
        return 0.0

    precision = intersection / len(set2)
    recall = intersection / len(set1)
    return (2 * precision * recall) / (precision + recall)


def token_similarity(tokens1, tokens2):
    return _token_similarity(tokens1, tokens2)


def calculate_similarity(str1, str2, mode="full"):
    """
    Tính độ giống nhau giữa 2 chuỗi (0.0 - 1.0)
    Sử dụng SequenceMatcher từ difflib
    """
    if not str1 or not str2:
        return 0.0
    
    tokens1 = tokenize_product_name(str1, mode=mode)
    tokens2 = tokenize_product_name(str2, mode=mode)
    if not tokens1 or not tokens2:
        return 0.0

    norm1 = " ".join(tokens1)
    norm2 = " ".join(tokens2)
    seq_ratio = SequenceMatcher(None, norm1, norm2).ratio()
    token_ratio = _token_similarity(tokens1, tokens2)
    return max(seq_ratio, token_ratio)


def fuzzy_match_product(search_term, threshold=0.7):
    """
    Tìm sản phẩm sử dụng fuzzy matching
    
    Args:
        search_term (str): Tên sản phẩm cần tìm
        threshold (float): Ngưỡng độ giống (default: 0.7 = 70%)
    
    Returns:
        QuerySet: Danh sách Product match
    """
    from core.product_models import Product
    
    if not search_term:
        return Product.objects.none()
    
    # Normalize search term
    normalized_search = normalize_product_name(search_term, mode="base")
    
    # First try: exact match (after normalization)
    products = Product.objects.all()
    exact_matches = []
    fuzzy_matches = []
    
    for product in products:
        normalized_product = normalize_product_name(product.base_name, mode="base")
        
        # Check exact match
        if normalized_product == normalized_search:
            exact_matches.append(product)
            continue
        
        # Check fuzzy match
        similarity = calculate_similarity(search_term, product.base_name, mode="base")
        if similarity >= threshold:
            fuzzy_matches.append((product, similarity))
    
    # Sort fuzzy matches by similarity (highest first)
    fuzzy_matches.sort(key=lambda x: x[1], reverse=True)
    fuzzy_products = [p for p, _ in fuzzy_matches]
    
    # Return exact matches first, then fuzzy matches
    all_matches = exact_matches + fuzzy_products
    
    # Convert to QuerySet
    if all_matches:
        product_ids = [p.id for p in all_matches]
        return Product.objects.filter(id__in=product_ids)
    
    return Product.objects.none()


def fuzzy_match_product_config(search_term, threshold=0.7):
    """
    Tìm ProductConfig sử dụng fuzzy matching
    
    Args:
        search_term (str): Tên cấu hình cần tìm
        threshold (float): Ngưỡng độ giống (default: 0.7 = 70%)
    
    Returns:
        QuerySet: Danh sách ProductConfig match
    """
    from core.product_models import ProductConfig
    
    if not search_term:
        return ProductConfig.objects.none()
    
    # Normalize search term
    normalized_search = normalize_product_name(search_term, mode="full")
    
    # Get all configs
    configs = ProductConfig.objects.all()
    exact_matches = []
    fuzzy_matches = []
    
    for config in configs:
        normalized_config = normalize_product_name(config.ten_san_pham, mode="full")
        
        # Check exact match
        if normalized_config == normalized_search:
            exact_matches.append(config)
            continue
        
        # Check fuzzy match
        similarity = calculate_similarity(search_term, config.ten_san_pham, mode="full")
        if similarity >= threshold:
            fuzzy_matches.append((config, similarity))
    
    # Sort fuzzy matches by similarity (highest first)
    fuzzy_matches.sort(key=lambda x: x[1], reverse=True)
    fuzzy_configs = [c for c, _ in fuzzy_matches]
    
    # Return exact matches first, then fuzzy matches
    all_matches = exact_matches + fuzzy_configs
    
    # Convert to QuerySet
    if all_matches:
        config_ids = [c.id for c in all_matches]
        return ProductConfig.objects.filter(id__in=config_ids)
    
    return ProductConfig.objects.none()


def find_best_product_match(search_term, threshold=0.7):
    """
    Tìm sản phẩm khớp nhất với search term
    
    Returns:
        tuple: (Product object or None, similarity score)
    """
    from core.product_models import Product
    
    if not search_term:
        return None, 0.0
    
    products = Product.objects.all()
    best_match = None
    best_score = 0.0
    
    for product in products:
        similarity = calculate_similarity(search_term, product.base_name, mode="base")
        if similarity >= threshold and similarity > best_score:
            best_match = product
            best_score = similarity
    
    return best_match, best_score


def find_best_config_match(search_term, threshold=0.7):
    """
    Tìm cấu hình sản phẩm khớp nhất với search term
    
    Returns:
        tuple: (ProductConfig object or None, similarity score)
    """
    from core.product_models import ProductConfig
    
    if not search_term:
        return None, 0.0
    
    configs = ProductConfig.objects.all()
    best_match = None
    best_score = 0.0
    
    for config in configs:
        similarity = calculate_similarity(search_term, config.ten_san_pham, mode="full")
        if similarity >= threshold and similarity > best_score:
            best_match = config
            best_score = similarity
    
    return best_match, best_score


# Example usage and testing
if __name__ == "__main__":
    # Test similarity
    print("Testing similarity:")
    print(f"'iPhone 8 Nhật,' vs 'iPhone 8 Nhật': {calculate_similarity('iPhone 8 Nhật,', 'iPhone 8 Nhật')}")
    print(f"'iPhone 8 Nhật, Mỹ' vs 'iPhone 8 Nhật Mỹ': {calculate_similarity('iPhone 8 Nhật, Mỹ', 'iPhone 8 Nhật Mỹ')}")
    print(f"'Xiaomi Mi 8 Lite ,' vs 'Xiaomi Mi 8 Lite': {calculate_similarity('Xiaomi Mi 8 Lite ,', 'Xiaomi Mi 8 Lite')}")
    print(f"'iPhone 11 (64GB, 128GB)' vs 'iPhone 11 64GB 128GB': {calculate_similarity('iPhone 11 (64GB, 128GB)', 'iPhone 11 64GB 128GB')}")
