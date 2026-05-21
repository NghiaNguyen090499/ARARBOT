from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.db.models import Q, Prefetch
from django.core.paginator import Paginator
import traceback
import logging

logger = logging.getLogger(__name__)

def customer_list(request):
    """
    List all customers with search and pagination
    """
    if not request.user.is_authenticated:
        return redirect('login')
        
    try:
        from .models import Customer, CustomerProductInterest
        from .product_utils import fuzzy_match_product, calculate_similarity
        
        # Get sort parameter
        sort_by = request.GET.get('sort', '-updated_at')
        # Validate sort parameter to prevent SQL injection
        allowed_sorts = [
            '-updated_at', 'updated_at',  # Mới nhất / Cũ nhất
            '-created_at', 'created_at',
            'name', '-name',
            'phone', '-phone'
        ]
        if sort_by not in allowed_sorts:
            sort_by = '-updated_at'
        
        # Base query with sorting
        customers = Customer.objects.all().order_by(sort_by)
        
        # Search
        query = request.GET.get('q', '').strip()
        if query:
            customers = customers.filter(
                Q(name__icontains=query) |
                Q(phone__icontains=query) |
                Q(store__icontains=query) |
                Q(chat_id__icontains=query)
            )
            
        # Filter by source
        source = request.GET.get('source', '').strip()
        if source:
            customers = customers.filter(source=source)

        # Filter by phone presence
        has_phone = request.GET.get('has_phone', '').strip().lower() in ('1', 'true', 'yes', 'on')
        if has_phone:
            customers = customers.exclude(phone__isnull=True).exclude(phone__exact='')

        # Filter by product interest presence
        has_interest = request.GET.get('has_interest', '').strip().lower() in ('1', 'true', 'yes', 'on')
        if has_interest:
            customers = customers.filter(
                Q(product_interests__isnull=False) |
                (Q(products_latest__isnull=False) & ~Q(products_latest__exact='')) |
                (Q(products_list__isnull=False) & ~Q(products_list=[]))
            ).distinct()
        
        # ✨ NEW: Filter by product name (fuzzy matching)
        product_search = request.GET.get('product', '').strip()
        product_matches = None
        if product_search:
            # Get threshold from request (default 0.7 = 70%)
            threshold = float(request.GET.get('threshold', '0.7'))
            
            # Find matching products using fuzzy search
            matched_products = fuzzy_match_product(product_search, threshold=threshold)
            
            if matched_products.exists():
                # Filter customers who have interest in these products
                customers = customers.filter(
                    product_interests__product__in=matched_products
                ).distinct()
                
                # Store matched products for display
                product_matches = []
                for product in matched_products:
                    similarity = calculate_similarity(product_search, product.base_name, mode="base")
                    product_matches.append({
                        'product': product,
                        'similarity': similarity * 100
                    })
                # Sort by similarity
                product_matches.sort(key=lambda x: x['similarity'], reverse=True)
            
        # Prefetch product interests for list display
        customers = customers.prefetch_related(
            Prefetch(
                'product_interests',
                queryset=CustomerProductInterest.objects.select_related(
                    'product',
                    'config_interested',
                ).order_by('-mentioned_at'),
            )
        )

        # Pagination
        paginator = Paginator(customers, 20) # 20 items per page
        page_number = request.GET.get('page')
        page_obj = paginator.get_page(page_number)
        
        # Get unique sources for filter dropdown
        sources = Customer.objects.values_list('source', flat=True).distinct()
        
        # Prepare sort options for template (avoid string comparison in template)
        sort_options = [
            {'value': '-updated_at', 'label': 'Mới nhất', 'selected': sort_by == '-updated_at'},
            {'value': 'updated_at', 'label': 'Cũ nhất', 'selected': sort_by == 'updated_at'},
            {'value': '-created_at', 'label': 'Ngày tạo (Mới)', 'selected': sort_by == '-created_at'},
            {'value': 'created_at', 'label': 'Ngày tạo (Cũ)', 'selected': sort_by == 'created_at'},
            {'value': 'name', 'label': 'Tên (A-Z)', 'selected': sort_by == 'name'},
            {'value': '-name', 'label': 'Tên (Z-A)', 'selected': sort_by == '-name'},
        ]
        
        context = {
            'page_obj': page_obj,
            'query': query,
            'current_source': source,
            'current_sort': sort_by,
            'sort_options': sort_options,
            'sources': sources,
            'has_phone': has_phone,
            'has_interest': has_interest,
            'product_search': product_search,  # ✨ Product search term
            'product_matches': product_matches,  # ✨ Matched products with similarity
        }
        return render(request, 'core/customer_list.html', context)
    except Exception as e:
        logger.exception("Error loading customer list: %s", e)
        
        # Instead of redirect, show error to help debug
        from django.http import HttpResponse
        return HttpResponse(f"""
        <h1>Error loading customer list</h1>
        <pre>{e}</pre>
        <pre>{traceback.format_exc()}</pre>
        <a href="/">Back to dashboard</a>
        """, status=500)


def customer_detail(request, customer_id):
    """
    Customer profile detail view
    """
    if not request.user.is_authenticated:
        return redirect('login')
        
    try:
        from .models import Customer
        customer = get_object_or_404(Customer, id=customer_id)
        
        # Get related info
        interested_products = customer.get_interested_products()
        
        context = {
            'customer': customer,
            'interested_products': interested_products,
            'conversation': customer.conversation,
        }
        return render(request, 'core/customer_detail.html', context)
    except Exception as e:
        logger.exception("Error loading customer detail: %s", e)
        return redirect('dashboard')
