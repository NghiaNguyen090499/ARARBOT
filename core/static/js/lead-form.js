/**
 * Form nhận yêu cầu tư vấn trên trang public.
 *
 * Việc của file này (form vẫn chạy được khi không có JS):
 *  1. Điền UTM + referrer theo kiểu "first touch" — giữ nguồn của lần vào đầu
 *     tiên trong sessionStorage, vì người ta thường đọc vài trang rồi mới điền,
 *     lúc đó URL đã không còn tham số UTM nữa.
 *  2. Gửi bằng fetch để không rời trang, và báo lỗi ngay tại chỗ.
 *  3. Bắn đúng một event chuyển đổi: lead_submit cho GA4/Plausible, Lead cho Meta Pixel.
 */
(function () {
    'use strict';

    var UTM_KEYS = ['utm_source', 'utm_medium', 'utm_campaign', 'utm_term', 'utm_content'];
    var STORE_KEY = 'ara:first-touch';

    function firstTouch() {
        var params = new URLSearchParams(window.location.search);
        var fromUrl = {};
        var hasUrlUtm = false;

        UTM_KEYS.forEach(function (key) {
            var value = params.get(key);
            if (value) {
                fromUrl[key] = value.slice(0, 160);
                hasUrlUtm = true;
            }
        });

        // Lần vào đầu tiên có UTM thì ghi lại; các trang sau đọc lại bản đã ghi.
        if (hasUrlUtm) {
            fromUrl.referrer = document.referrer || '';
            try {
                if (!window.sessionStorage.getItem(STORE_KEY)) {
                    window.sessionStorage.setItem(STORE_KEY, JSON.stringify(fromUrl));
                }
            } catch (e) { /* chặn storage: vẫn dùng giá trị trong URL */ }
            return fromUrl;
        }

        try {
            var saved = window.sessionStorage.getItem(STORE_KEY);
            if (saved) return JSON.parse(saved);
        } catch (e) { /* bỏ qua */ }

        return { referrer: document.referrer || '' };
    }

    function trackConversion(form, eventId) {
        var industry = (form.querySelector('[name="industry"]') || {}).value || '';
        if (typeof window.gtag === 'function') {
            window.gtag('event', 'lead_submit', {
                landing_path: window.location.pathname,
                industry: industry
            });
        }
        if (window.plausible) {
            window.plausible('lead_submit', { props: { path: window.location.pathname, industry: industry } });
        }
        if (typeof window.fbq === 'function') {
            // eventID trùng với sự kiện server gửi qua Conversions API -> Meta đếm một lần.
            window.fbq('track', 'Lead', { content_category: industry }, eventId ? { eventID: eventId } : undefined);
        }
    }

    function init(form) {
        var status = form.querySelector('.lead-form__status');
        var submit = form.querySelector('.lead-form__submit');
        var source = firstTouch();

        UTM_KEYS.forEach(function (key) {
            var input = form.querySelector('[name="' + key + '"]');
            if (input && source[key]) input.value = source[key];
        });
        var referrerInput = form.querySelector('[name="referrer"]');
        if (referrerInput) referrerInput.value = (source.referrer || '').slice(0, 500);

        function setStatus(state, message) {
            if (!status) return;
            status.dataset.state = state;
            status.textContent = message;
        }

        // Không có JS thì view redirect về ?lead=ok — hiện lại thông báo ở đây.
        var flag = new URLSearchParams(window.location.search).get('lead');
        if (flag === 'ok') {
            form.classList.add('lead-form--done');
            setStatus('ok', 'Đã nhận yêu cầu. Bên em sẽ gọi lại trong giờ làm việc.');
        } else if (flag === 'error') {
            setStatus('error', 'Gửi chưa được. Kiểm tra lại tên và số điện thoại giúp em nhé.');
        }

        form.addEventListener('submit', function (event) {
            var name = form.querySelector('[name="name"]');
            var phone = form.querySelector('[name="phone"]');

            if (name) name.setAttribute('aria-invalid', name.value.trim().length < 2 ? 'true' : 'false');
            if (phone) {
                var digits = phone.value.replace(/[^0-9+]/g, '');
                phone.setAttribute('aria-invalid', digits.length < 10 ? 'true' : 'false');
            }
            if (name && name.value.trim().length < 2) {
                event.preventDefault();
                setStatus('error', 'Vui lòng nhập tên của bạn.');
                name.focus();
                return;
            }
            if (phone && phone.value.replace(/[^0-9+]/g, '').length < 10) {
                event.preventDefault();
                setStatus('error', 'Số điện thoại chưa đủ. Nhập dạng 0912345678 giúp em nhé.');
                phone.focus();
                return;
            }

            if (!window.fetch || !window.FormData) return;   // để form post thường

            event.preventDefault();

            var payload = {};
            new FormData(form).forEach(function (value, key) {
                if (key === 'csrfmiddlewaretoken') return;
                payload[key] = value;
            });

            var token = (form.querySelector('[name="csrfmiddlewaretoken"]') || {}).value || '';
            if (submit) submit.disabled = true;
            setStatus('', 'Đang gửi…');

            window.fetch(form.getAttribute('action'), {
                method: 'POST',
                credentials: 'same-origin',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': token,
                    Accept: 'application/json'
                },
                body: JSON.stringify(payload)
            }).then(function (response) {
                return response.text().then(function (body) {
                    var data = null;
                    try { data = body ? JSON.parse(body) : null; } catch (e) { data = null; }
                    if (!response.ok || !data || !data.ok) {
                        throw new Error(
                            (data && (data.error || data.message)) ||
                            'Gửi chưa được, bạn thử lại giúp em nhé.'
                        );
                    }
                    return data;
                });
            }).then(function (data) {
                form.classList.add('lead-form--done');
                setStatus('ok', data.message || 'Đã nhận yêu cầu. Bên em sẽ gọi lại trong giờ làm việc.');
                trackConversion(form, data.event_id);
            }).catch(function (error) {
                setStatus('error', error.message || 'Gửi chưa được, bạn thử lại giúp em nhé.');
            }).then(function () {
                if (submit) submit.disabled = false;
            });
        });
    }

    function mountAll() {
        Array.prototype.forEach.call(document.querySelectorAll('form.lead-form'), init);
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', mountAll);
    } else {
        mountAll();
    }
})();
