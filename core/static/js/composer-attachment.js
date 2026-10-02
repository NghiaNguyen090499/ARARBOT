/**
 * Gửi ảnh cho khách từ composer — plugin của ChatComposer.
 *
 * Luồng giống Messenger/Zalo: chọn ảnh là gửi luôn, bubble hiện ngay với ảnh
 * preview cục bộ + thanh tiến trình, xong thì đổi sang "✓ Đã gửi", lỗi thì
 * bubble chuyển đỏ kèm lý do.
 *
 * Backend: POST /api_dashboard/send-attachment/ (multipart: session_id, file)
 */
(function () {
    'use strict';

    if (!window.ChatComposer) return;

    var UPLOAD_URL = '/api_dashboard/send-attachment/';
    var MAX_BYTES = 5 * 1024 * 1024;
    var ALLOWED = ['image/jpeg', 'image/png', 'image/gif', 'image/webp'];

    function csrfToken() {
        if (window.ARAR && typeof window.ARAR.csrfToken === 'function') {
            return window.ARAR.csrfToken();
        }
        var node = document.querySelector('[name=csrfmiddlewaretoken]');
        if (node && node.value) return node.value;
        var match = document.cookie.match(/(?:^|; )csrftoken=([^;]*)/);
        return match ? decodeURIComponent(match[1]) : '';
    }

    function toast(kind, message) {
        if (window.Toast && typeof window.Toast[kind] === 'function') {
            window.Toast[kind](message);
        } else if (window.console) {
            window.console.warn('[attachment]', message);
        }
    }

    window.ChatComposer.use(function (api) {
        var form = api.elements.form;
        var input = api.elements.input;
        var attachBtn = form.querySelector('.composer-attach');
        var fileInput = form.querySelector('.composer-file-input');
        if (!attachBtn || !fileInput) return;

        function sessionId() {
            return form.getAttribute('data-session-id') || '';
        }

        attachBtn.addEventListener('click', function (e) {
            e.preventDefault();
            if (input.disabled) {
                toast('error', 'Cần nhấn Tiếp quản trước khi gửi ảnh.');
                return;
            }
            fileInput.click();
        });

        fileInput.addEventListener('change', function () {
            var file = fileInput.files && fileInput.files[0];
            fileInput.value = '';           // chọn lại cùng một file vẫn bắn change
            if (!file) return;

            if (ALLOWED.indexOf(file.type) === -1) {
                toast('error', 'Chỉ gửi được ảnh JPG, PNG, GIF hoặc WEBP.');
                return;
            }
            if (file.size > MAX_BYTES) {
                toast('error', 'Ảnh vượt quá ' + (MAX_BYTES / 1024 / 1024) + 'MB.');
                return;
            }
            if (!sessionId()) {
                toast('error', 'Không xác định được hội thoại để gửi ảnh.');
                return;
            }

            upload(file);
        });

        function upload(file) {
            var previewUrl = window.URL && window.URL.createObjectURL
                ? window.URL.createObjectURL(file)
                : '';
            var pending = window.ChatThread
                ? window.ChatThread.addPending({ previewUrl: previewUrl, fileName: file.name })
                : null;

            var payload = new FormData();
            payload.append('session_id', sessionId());
            payload.append('file', file);

            attachBtn.disabled = true;

            // FormData: KHÔNG set Content-Type để fetch tự sinh boundary.
            window.fetch(UPLOAD_URL, {
                method: 'POST',
                credentials: 'same-origin',
                headers: { 'X-CSRFToken': csrfToken(), Accept: 'application/json' },
                body: payload
            }).then(function (response) {
                return response.text().then(function (body) {
                    var data = null;
                    try { data = body ? JSON.parse(body) : null; } catch (err) { data = null; }
                    if (!response.ok || !data || !data.ok) {
                        var message = (data && data.error) || response.statusText || 'Không gửi được ảnh';
                        var error = new Error(message);
                        error.status = response.status;
                        throw error;
                    }
                    return data;
                });
            }).then(function (data) {
                if (pending) pending.confirm({ id: data.message_id, ts: data.timestamp });
            }).catch(function (err) {
                if (pending) pending.fail('Gửi ảnh lỗi');
                toast('error', 'Lỗi khi gửi ảnh: ' + (err.message || 'không rõ nguyên nhân'));
            }).then(function () {
                attachBtn.disabled = input.disabled;
                if (previewUrl && window.URL && window.URL.revokeObjectURL) {
                    // Giữ blob thêm chút để bubble đã render kịp hiển thị ảnh.
                    window.setTimeout(function () { window.URL.revokeObjectURL(previewUrl); }, 30000);
                }
            });
        }
    });
})();
