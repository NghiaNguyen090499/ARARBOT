(function () {
    'use strict';

    function getCookie(name) {
        var prefix = name + '=';
        var cookies = document.cookie ? document.cookie.split(';') : [];
        for (var index = 0; index < cookies.length; index += 1) {
            var cookie = cookies[index].trim();
            if (cookie.indexOf(prefix) === 0) return decodeURIComponent(cookie.slice(prefix.length));
        }
        return null;
    }

    function getCSRFToken() {
        var metaTag = document.querySelector('meta[name="csrf-token"]');
        var csrfInput = document.querySelector('[name="csrfmiddlewaretoken"]');
        return getCookie('csrftoken')
            || (metaTag && metaTag.content)
            || (csrfInput && csrfInput.value)
            || null;
    }

    function showMessage(message, type) {
        if (window.Toast && typeof window.Toast[type || 'success'] === 'function') {
            window.Toast[type || 'success'](message);
            return;
        }
        var toast = document.createElement('div');
        toast.className = 'zi-toast ' + (type || 'success');
        toast.textContent = message;
        toast.setAttribute('role', type === 'error' ? 'alert' : 'status');
        document.body.appendChild(toast);
        window.setTimeout(function () {
            toast.style.opacity = '0';
            toast.style.transform = 'translateX(400px)';
            window.setTimeout(function () { toast.remove(); }, 300);
        }, 3000);
    }

    async function runSync(buttonId, endpoint, loadingText, payload, successMessage) {
        var button = document.getElementById(buttonId);
        if (!button || button.disabled) return;
        var originalText = button.textContent;
        button.disabled = true;
        button.classList.add('loading');
        button.textContent = loadingText;

        try {
            var request = window.ARAR && typeof window.ARAR.api === 'function'
                ? window.ARAR.api
                : function (url, options) {
                    var csrfToken = getCSRFToken();
                    if (!csrfToken) return Promise.reject(new Error('Không tìm thấy CSRF token'));
                    return fetch(url, options).then(function (response) {
                        return response.json().then(function (data) {
                            if (!response.ok) throw new Error(data.error || response.statusText);
                            return data;
                        });
                    });
                };
            var data = await request(endpoint, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: payload ? JSON.stringify(payload) : undefined,
                timeout: 30000
            });
            if (!data || !data.success) throw new Error((data && data.error) || 'Không thể đồng bộ dữ liệu');
            showMessage(successMessage(data), 'success');
            window.setTimeout(function () { window.location.reload(); }, 1200);
        } catch (error) {
            showMessage('Lỗi: ' + error.message, 'error');
        } finally {
            button.disabled = false;
            button.classList.remove('loading');
            button.textContent = originalText;
        }
    }

    window.syncProfiles = function () {
        return runSync('btnSyncProfiles', '/zalo/sync-profiles/', 'Đang đồng bộ…', null, function (data) {
            return data.message;
        });
    };

    window.syncUserList = function () {
        var oaId = new URLSearchParams(window.location.search).get('oa_id') || null;
        return runSync(
            'btnSyncUsers',
            '/zalo/sync-user-list/',
            'Đang đồng bộ…',
            { oa_id: oaId, offset: 0, count: 50 },
            function (data) {
                var result = data.data || {};
                return data.message + ' (Tổng: ' + (result.total || 0)
                    + ', Mới: ' + (result.created || 0)
                    + ', Cập nhật: ' + (result.updated || 0) + ')';
            }
        );
    };
}());
