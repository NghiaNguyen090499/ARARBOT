"""
Bộ lọc dùng chung cho /sales/ và /customers/.

Hai việc lặp đi lặp lại ở hai trang đó mà template thuần làm sai được:

* **Tiền**: ``{{ value|floatformat:0 }}đ`` in ra ``1250000000đ``. Không ai đọc
  được con số đó trong một ô bảng, và nó là con số quan trọng nhất trang.
* **Phân trang giữ bộ lọc**: mỗi link phân trang đang tự ghép tay
  ``?page=..&q=..&source=..``. Ghép thiếu một tham số là mất bộ lọc khi sang
  trang 2, và ở /sales/ còn mất cả tab đang mở.
"""
from django import template
from django.utils.http import urlencode

register = template.Library()


@register.filter(name='vnd')
def vnd(value):
    """
    Số tiền VNĐ ở dạng đọc được: ``1,25 tỷ`` / ``12,5 tr`` / ``850 N``.

    Rút gọn thay vì chấm phân cách nghìn vì các ô này rất hẹp: một cột bảng
    không đủ chỗ cho ``1.250.000.000đ`` mà không xuống dòng hoặc tràn ngang.
    Con số đầy đủ vẫn có trong ``title`` (xem bộ lọc ``vnd_full``).
    """
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        return '0đ'

    sign = '-' if amount < 0 else ''
    amount = abs(amount)

    for threshold, unit in ((1_000_000_000, 'tỷ'), (1_000_000, 'tr'), (1_000, 'N')):
        if amount >= threshold:
            scaled = amount / threshold
            # Một chữ số thập phân là đủ để phân biệt 1,2 tỷ với 1,9 tỷ; nhiều
            # hơn chỉ làm ô bảng dài ra mà không thêm thông tin cho sales.
            text = f'{scaled:.1f}'.rstrip('0').rstrip('.').replace('.', ',')
            return f'{sign}{text} {unit}'

    return f'{sign}{amount:,.0f}'.replace(',', '.') + 'đ'


@register.filter(name='vnd_full')
def vnd_full(value):
    """Số tiền đầy đủ có dấu chấm phân cách, dùng cho tooltip."""
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        return '0đ'
    return f'{amount:,.0f}'.replace(',', '.') + 'đ'


@register.simple_tag(takes_context=True)
def qs(context, **overrides):
    """
    Querystring hiện tại kèm vài tham số được thay/bỏ.

    ``{% qs page=3 %}`` giữ nguyên mọi bộ lọc đang bật và chỉ đổi ``page``.
    Truyền chuỗi rỗng để xoá một tham số: ``{% qs page='' %}``.
    """
    request = context.get('request')
    params = request.GET.copy() if request is not None else {}
    try:
        params = params.copy()
    except AttributeError:  # dict thường trong test render thủ công
        params = dict(params)

    for key, value in overrides.items():
        if value in (None, ''):
            try:
                params.pop(key, None)
            except KeyError:
                pass
        else:
            params[key] = value

    try:
        encoded = params.urlencode()
    except AttributeError:
        encoded = urlencode(params)
    return f'?{encoded}' if encoded else '?'


@register.filter(name='blank_dash')
def blank_dash(value):
    """Giá trị rỗng hiện dấu gạch, không hiện ô trắng trông như lỗi tải."""
    text = str(value or '').strip()
    return text or '—'


@register.filter(name='get_item')
def get_item(mapping, key):
    """``{{ labels|get_item:code }}`` — tra dict trong template."""
    try:
        return mapping.get(key, key)
    except AttributeError:
        return key
