/**
 * Ghi lượt bấm các nút liên hệ ([data-contact]) trên trang public:
 *  - server: POST /lien-he/bam/ bằng sendBeacon (không chặn việc mở Zalo/Messenger);
 *  - GA4: event contact_click; Meta Pixel: event chuẩn "Contact".
 * Nguồn (UTM) lấy theo "first touch" mà lead-form.js đã lưu trong sessionStorage.
 * Đồng thời ẩn nút nổi khi form #contact đang hiện trên màn hình (khỏi che form).
 */
(function () {
    'use strict';

    function firstTouch() {
        try { return JSON.parse(window.sessionStorage.getItem('ara:first-touch') || '{}') || {}; }
        catch (e) { return {}; }
    }

    function utmFromUrl() {
        var params = new URLSearchParams(window.location.search), out = {};
        ['utm_source', 'utm_medium', 'utm_campaign', 'utm_content'].forEach(function (k) {
            if (params.get(k)) out[k] = params.get(k).slice(0, 160);
        });
        return out;
    }

    function track(channel, placement) {
        var source = Object.assign({}, firstTouch(), utmFromUrl());
        var payload = {
            channel: channel,
            placement: placement || '',
            path: window.location.pathname,
            utm_source: source.utm_source || '',
            utm_medium: source.utm_medium || '',
            utm_campaign: source.utm_campaign || '',
            utm_content: source.utm_content || '',
            referrer: (source.referrer || document.referrer || '').slice(0, 300)
        };
        try {
            var blob = new Blob([JSON.stringify(payload)], { type: 'application/json' });
            if (!(navigator.sendBeacon && navigator.sendBeacon('/lien-he/bam/', blob))) {
                window.fetch('/lien-he/bam/', { method: 'POST', body: JSON.stringify(payload),
                    headers: { 'Content-Type': 'application/json' }, keepalive: true });
            }
        } catch (e) { /* không được làm hỏng việc mở link */ }
        if (typeof window.gtag === 'function') {
            window.gtag('event', 'contact_click', { channel: channel, placement: placement || '', page_path: payload.path });
        }
        if (typeof window.fbq === 'function') {
            window.fbq('track', 'Contact', { content_category: channel });
        }
    }

    document.addEventListener('click', function (event) {
        var link = event.target.closest && event.target.closest('[data-contact]');
        if (!link) return;
        track(link.dataset.contact, link.dataset.placement);
        // Trang không có form (vd. danh sách bài): "Để lại số" đưa về form ở trang chủ.
        if (link.dataset.contact === 'form' && link.getAttribute('href') === '#contact' && !document.getElementById('contact')) {
            event.preventDefault();
            window.location.href = '/#contact';
        }
    });

    var float = document.getElementById('contactFloat');
    var form = document.getElementById('contact');
    if (float && form && 'IntersectionObserver' in window) {
        new IntersectionObserver(function (entries) {
            float.classList.toggle('is-hidden', entries[0].isIntersecting);
        }, { threshold: 0.15 }).observe(form);
    }
})();
