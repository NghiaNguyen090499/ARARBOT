/**
 * Typing indicator giữa các nhân viên — plugin của ChatComposer.
 *
 * Mục đích: hai nhân viên mở cùng một hội thoại thì thấy được "Minh đang trả
 * lời", tránh gửi hai câu trả lời cho cùng một khách.
 *
 * Trang chủ động cung cấp kênh gửi:
 *   window.ChatRealtime = { send: fn(obj), getSessionId: fn() }
 * và gọi window.ChatTyping.handleEvent(data) khi nhận sự kiện agent_typing.
 */
(function () {
    'use strict';

    var SEND_INTERVAL = 3000;   // gửi lại "đang gõ" tối đa 3 giây/lần
    var STOP_DELAY = 4000;      // ngừng gõ 4 giây thì báo đã dừng

    // Mỗi tab một id để tự bỏ qua sự kiện do chính mình phát ra.
    var CLIENT_ID = 'c' + Math.random().toString(36).slice(2, 10);

    function realtime() {
        return window.ChatRealtime || null;
    }

    function currentSessionId(form) {
        var rt = realtime();
        if (rt && typeof rt.getSessionId === 'function') {
            var id = rt.getSessionId();
            if (id) return id;
        }
        return form ? (form.getAttribute('data-session-id') || '') : '';
    }

    function emit(form, typing) {
        var rt = realtime();
        if (!rt || typeof rt.send !== 'function') return;
        var sessionId = currentSessionId(form);
        if (!sessionId) return;
        rt.send({
            type: 'agent_typing',
            typing: !!typing,
            client_id: CLIENT_ID,
            session_id: sessionId
        });
    }

    window.ChatTyping = {
        clientId: CLIENT_ID,

        /** Xử lý sự kiện agent_typing nhận từ WebSocket. */
        handleEvent: function (data) {
            if (!data || data.type !== 'agent_typing') return false;
            if (data.client_id && data.client_id === CLIENT_ID) return true;  // chính mình

            var form = document.querySelector('form[data-composer]');
            var expected = currentSessionId(form);
            if (expected && data.session_id && data.session_id !== expected) return true;

            if (!window.ChatThread) return true;
            if (data.typing === false) window.ChatThread.clearTyping();
            else window.ChatThread.setTyping(data.name);
            return true;
        }
    };

    if (!window.ChatComposer) return;

    window.ChatComposer.use(function (api) {
        var form = api.elements.form;
        var input = api.elements.input;
        var lastSent = 0;
        var stopTimer = null;

        function scheduleStop() {
            if (stopTimer) window.clearTimeout(stopTimer);
            stopTimer = window.setTimeout(function () {
                lastSent = 0;
                emit(form, false);
            }, STOP_DELAY);
        }

        input.addEventListener('input', function () {
            if (input.disabled) return;
            if (!input.value.trim()) {
                lastSent = 0;
                if (stopTimer) window.clearTimeout(stopTimer);
                emit(form, false);
                return;
            }
            var now = Date.now();
            if (now - lastSent > SEND_INTERVAL) {
                lastSent = now;
                emit(form, true);
            }
            scheduleStop();
        });

        input.addEventListener('blur', function () {
            if (stopTimer) window.clearTimeout(stopTimer);
            if (lastSent) {
                lastSent = 0;
                emit(form, false);
            }
        });

        form.addEventListener('submit', function () {
            if (stopTimer) window.clearTimeout(stopTimer);
            lastSent = 0;
            emit(form, false);
        });
    });
})();
