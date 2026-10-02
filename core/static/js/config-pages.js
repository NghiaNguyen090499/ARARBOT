/**
 * Tiện ích dùng chung cho khu "Thiết lập bot".
 *
 * Gom lại một chỗ vì cả 6 trang đều lặp đúng ba việc: đọc CSRF token, POST
 * JSON rồi hiện toast, và dựng DOM bằng textContent (không dùng innerHTML với
 * dữ liệu người dùng — nội dung tin nhắn khách là dữ liệu không tin cậy).
 */
window.CfgUI = (function () {
    'use strict';

    function csrfToken() {
        const match = document.cookie.split('; ').find((row) => row.startsWith('csrftoken='));
        return match ? match.split('=')[1] : '';
    }

    function notify(type, message) {
        if (window.Toast && typeof window.Toast[type] === 'function') {
            window.Toast[type](message);
        } else if (type === 'error') {
            window.alert(message);
        }
    }

    /** POST JSON. Trả payload khi thành công, ném Error kèm thông báo tiếng Việt khi lỗi. */
    async function post(url, data) {
        let response;
        try {
            response = await fetch(url, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
                body: JSON.stringify(data || {}),
            });
        } catch (error) {
            throw new Error('Không kết nối được máy chủ. Kiểm tra mạng rồi thử lại.');
        }
        const payload = await response.json().catch(() => ({}));
        if (!response.ok || payload.ok === false) {
            throw new Error(payload.error || `Yêu cầu thất bại (${response.status}).`);
        }
        return payload;
    }

    /** POST multipart (upload tệp). */
    async function postForm(url, formData) {
        let response;
        try {
            response = await fetch(url, {
                method: 'POST',
                headers: { 'X-CSRFToken': csrfToken() },
                body: formData,
            });
        } catch (error) {
            throw new Error('Không kết nối được máy chủ. Kiểm tra mạng rồi thử lại.');
        }
        const payload = await response.json().catch(() => ({}));
        if (!response.ok || payload.ok === false) {
            throw new Error(payload.error || `Tải lên thất bại (${response.status}).`);
        }
        return payload;
    }

    async function get(url) {
        const response = await fetch(url, { headers: { 'X-Requested-With': 'XMLHttpRequest' } });
        const payload = await response.json().catch(() => ({}));
        if (!response.ok || payload.ok === false) {
            throw new Error(payload.error || `Không tải được dữ liệu (${response.status}).`);
        }
        return payload;
    }

    /**
     * Bọc một hành động: khoá nút khi đang chạy, hiện toast theo kết quả.
     * Trả về payload hoặc null nếu lỗi — caller tự quyết định làm gì tiếp.
     */
    async function run(button, action, successMessage) {
        const label = button ? button.textContent : '';
        if (button) {
            button.disabled = true;
            button.dataset.busy = '1';
        }
        try {
            const payload = await action();
            notify('success', successMessage || payload.message || 'Đã lưu.');
            return payload;
        } catch (error) {
            notify('error', error.message);
            return null;
        } finally {
            if (button) {
                button.disabled = false;
                delete button.dataset.busy;
                if (label) button.textContent = label;
            }
        }
    }

    /** Tạo element với text an toàn (không parse HTML). */
    function el(tag, options) {
        const node = document.createElement(tag);
        const config = options || {};
        if (config.className) node.className = config.className;
        if (config.text !== undefined) node.textContent = config.text;
        if (config.attrs) {
            Object.entries(config.attrs).forEach(([key, value]) => {
                if (value !== null && value !== undefined && value !== false) {
                    node.setAttribute(key, value);
                }
            });
        }
        (config.children || []).forEach((child) => child && node.appendChild(child));
        return node;
    }

    function readJsonScript(id) {
        const node = document.getElementById(id);
        if (!node) return null;
        try {
            return JSON.parse(node.textContent);
        } catch (error) {
            return null;
        }
    }

    /** Modal đơn giản: mở/đóng bằng Escape + click nền, trả focus về nút mở. */
    function bindModal(modal) {
        if (!modal) return { open() {}, close() {} };
        let opener = null;

        function close() {
            modal.hidden = true;
            document.body.style.removeProperty('overflow');
            if (opener && document.contains(opener)) opener.focus();
        }

        function open(trigger) {
            opener = trigger || document.activeElement;
            modal.hidden = false;
            document.body.style.overflow = 'hidden';
            const focusable = modal.querySelector('input, select, textarea, button');
            if (focusable) focusable.focus();
        }

        modal.addEventListener('click', (event) => {
            if (event.target === modal || event.target.closest('[data-close]')) close();
        });
        document.addEventListener('keydown', (event) => {
            if (event.key === 'Escape' && !modal.hidden) close();
        });

        return { open, close };
    }

    function confirmAction(message) {
        return window.confirm(message);
    }

    return { csrfToken, notify, post, postForm, get, run, el, readJsonScript, bindModal, confirmAction };
})();
