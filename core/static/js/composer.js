/**
 * Composer v2 — hành vi ô nhập tin nhắn dùng chung cho trang chi tiết hội thoại
 * và panel chat trong dashboard.
 *
 * Tham chiếu hành vi từ Facebook Messenger / Zalo OA:
 *  1. Ô nhập tự giãn 1 -> 6 dòng rồi mới cuộn bên trong (không giật khung chat).
 *  2. Enter gửi / Shift+Enter xuống dòng, CÓ chặn IME: gõ tiếng Việt (Telex/VNI)
 *     đang dở dấu mà bấm Enter sẽ không gửi tin nhắn thiếu chữ.
 *  3. Nút gửi chỉ sáng khi có nội dung, kích thước cố định -> không layout shift.
 *  4. Nháp (draft) được giữ theo từng hội thoại, đổi hội thoại rồi quay lại vẫn còn.
 *  5. Khi ô nhập cao lên, khung tin nhắn vẫn được ghim ở đáy nếu đang ở đáy.
 *
 * Cách dùng:
 *   window.ChatComposer.mount(root);          // mount mọi form [data-composer]
 *   const c = window.ChatComposer.get(input); // lấy controller
 *   c.setSending(true|false); c.clear(); c.setValue(text); c.focus();
 */
(function () {
    'use strict';

    var DRAFT_PREFIX = 'ara:composer-draft:';
    var DRAFT_SAVE_DELAY = 350;
    var CONTROLLERS = [];
    var PLUGINS = [];

    var EMOJI_GROUPS = [
        {
            title: 'Thường dùng',
            items: ['👍', '🙏', '❤️', '😊', '😍', '😁', '😂', '🥰',
                    '😉', '😅', '🤝', '👏', '💪', '✨', '🔥', '💯']
        },
        {
            title: 'Cảm xúc',
            items: ['😀', '😃', '😄', '😆', '🙂', '😌', '😎', '🤗',
                    '🤔', '😐', '😴', '😢', '😭', '😱', '😡', '🤯']
        },
        {
            title: 'Bán hàng',
            items: ['✅', '❌', '⚠️', '📌', '📞', '💬', '📩', '🎁',
                    '💰', '💳', '🛒', '📦', '🚚', '🏷️', '⭐', '🎉']
        },
        {
            title: 'Khác',
            items: ['☀️', '🌸', '🍀', '⏰', '📅', '📝', '🔎', '🔔',
                    '🚀', '🎯', '💡', '🧾', '🏆', '🤞', '👌', '🙌']
        }
    ];

    function readMaxHeight(input) {
        var raw = window.getComputedStyle(input).maxHeight;
        var value = parseInt(raw, 10);
        return isNaN(value) ? 148 : value;
    }

    function readBorderY(input) {
        var style = window.getComputedStyle(input);
        if (style.boxSizing !== 'border-box') return 0;
        return (parseFloat(style.borderTopWidth) || 0) + (parseFloat(style.borderBottomWidth) || 0);
    }

    /** Khung cuộn tin nhắn của panel chứa composer (để ghim đáy khi ô nhập giãn). */
    function findScroller(form) {
        var panel = form.closest('.chat-panel') || form.closest('.conversation-page') || document;
        return panel.querySelector ? panel.querySelector('.message-scroll, #messagesBody') : null;
    }

    function createController(form) {
        var input = form.querySelector('.composer-input');
        var sendBtn = form.querySelector('.composer-send');
        if (!input || !sendBtn) return null;

        var composer = form.closest('.composer') || form.parentElement;
        var counter = composer ? composer.querySelector('.composer-counter') : null;
        var meta = composer ? composer.querySelector('.composer-meta') : null;
        var field = form.querySelector('.composer-field') || form;
        var emojiBtn = form.querySelector('.composer-emoji');
        var maxLength = parseInt(input.getAttribute('maxlength'), 10) || 0;

        var draftTimer = null;
        var emojiPanel = null;
        var api = {};

        function sessionKey() {
            var id = form.getAttribute('data-session-id') || '';
            return id ? DRAFT_PREFIX + id : '';
        }

        /* ---------- tự giãn chiều cao ---------- */
        function autoGrow() {
            var scroller = findScroller(form);
            var pinned = scroller
                ? (scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight) < 48
                : false;

            var maxHeight = readMaxHeight(input);
            var borderY = readBorderY(input);

            input.style.height = 'auto';
            var needed = input.scrollHeight + borderY;
            var next = Math.min(needed, maxHeight);
            input.style.height = next + 'px';
            input.style.overflowY = needed > maxHeight ? 'auto' : 'hidden';

            if (pinned && scroller) {
                scroller.scrollTop = scroller.scrollHeight;
            }
        }

        /* ---------- trạng thái nút gửi + đếm ký tự ---------- */
        function refresh() {
            var hasText = input.value.trim().length > 0;
            var blocked = input.disabled || form.classList.contains('is-sending');
            var ready = hasText && !blocked;

            sendBtn.classList.toggle('is-ready', ready);
            if (!form.classList.contains('is-sending')) {
                sendBtn.disabled = !ready;
            }
            // Mọi nút icon (đính kèm, câu trả lời nhanh, emoji) theo trạng thái ô nhập
            var iconButtons = form.querySelectorAll('.composer-icon-btn');
            Array.prototype.forEach.call(iconButtons, function (button) {
                button.disabled = input.disabled;
            });
            if (input.disabled) closeEmoji();

            if (counter && maxLength) {
                var used = input.value.length;
                var show = used >= Math.floor(maxLength * 0.8);
                counter.hidden = !show;
                if (show) {
                    counter.textContent = used + '/' + maxLength;
                    counter.classList.toggle('is-danger', used >= maxLength - 50);
                    counter.classList.toggle('is-warning', used < maxLength - 50);
                }
            }
        }

        /* ---------- nháp ---------- */
        function saveDraft() {
            var key = sessionKey();
            if (!key) return;
            try {
                var value = input.value;
                if (value.trim()) {
                    window.localStorage.setItem(key, value);
                } else {
                    window.localStorage.removeItem(key);
                }
            } catch (e) { /* localStorage bị chặn: bỏ qua */ }
        }

        function queueDraftSave() {
            if (draftTimer) window.clearTimeout(draftTimer);
            draftTimer = window.setTimeout(saveDraft, DRAFT_SAVE_DELAY);
        }

        function clearDraft() {
            var key = sessionKey();
            if (draftTimer) window.clearTimeout(draftTimer);
            if (!key) return;
            try { window.localStorage.removeItem(key); } catch (e) { /* noop */ }
        }

        function restoreDraft() {
            var key = sessionKey();
            if (!key || input.value.trim() || input.disabled) return;
            try {
                var draft = window.localStorage.getItem(key);
                if (draft) input.value = draft;
            } catch (e) { /* noop */ }
        }

        /* ---------- emoji ---------- */
        function buildEmojiPanel() {
            var panel = document.createElement('div');
            panel.className = 'composer-emoji-panel';
            panel.hidden = true;
            panel.setAttribute('role', 'dialog');
            panel.setAttribute('aria-label', 'Chọn biểu tượng cảm xúc');

            EMOJI_GROUPS.forEach(function (group) {
                var title = document.createElement('div');
                title.className = 'composer-emoji-group-title';
                title.textContent = group.title;
                panel.appendChild(title);

                var grid = document.createElement('div');
                grid.className = 'composer-emoji-grid';
                group.items.forEach(function (emoji) {
                    var btn = document.createElement('button');
                    btn.type = 'button';
                    btn.className = 'composer-emoji-item';
                    btn.textContent = emoji;
                    btn.setAttribute('aria-label', emoji);
                    btn.addEventListener('click', function () {
                        insertAtCaret(emoji);
                    });
                    grid.appendChild(btn);
                });
                panel.appendChild(grid);
            });

            return panel;
        }

        function insertAtCaret(text) {
            if (input.disabled) return;
            input.focus();
            // execCommand giữ được undo stack (Ctrl+Z); nếu trình duyệt không hỗ trợ
            // thì so sánh value để biết có cần fallback, tránh chèn 2 lần.
            var before = input.value;
            try {
                if (document.execCommand) document.execCommand('insertText', false, text);
            } catch (e) { /* fallback bên dưới */ }

            if (input.value === before) {
                var start = input.selectionStart || 0;
                var end = input.selectionEnd || 0;
                input.setRangeText(text, start, end, 'end');
            }
            autoGrow();
            refresh();
            queueDraftSave();
        }

        function openEmoji() {
            if (!emojiBtn || input.disabled) return;
            if (!emojiPanel) {
                emojiPanel = buildEmojiPanel();
                field.appendChild(emojiPanel);
            }
            emojiPanel.hidden = false;
            emojiBtn.setAttribute('aria-expanded', 'true');
        }

        function closeEmoji() {
            if (!emojiPanel || emojiPanel.hidden) return;
            emojiPanel.hidden = true;
            if (emojiBtn) emojiBtn.setAttribute('aria-expanded', 'false');
        }

        function toggleEmoji() {
            if (emojiPanel && !emojiPanel.hidden) closeEmoji();
            else openEmoji();
        }

        /* ---------- gắn sự kiện ---------- */
        input.addEventListener('input', function () {
            autoGrow();
            refresh();
            queueDraftSave();
        });

        input.addEventListener('keydown', function (e) {
            if (e.key === 'Escape') {
                closeEmoji();
                return;
            }
            if (e.key !== 'Enter' || e.shiftKey || e.altKey || e.ctrlKey || e.metaKey) return;

            // Chặn IME: bộ gõ tiếng Việt (Telex/VNI, Unikey/EVKey, IME Android/iOS)
            // dùng Enter để chốt ký tự đang soạn. Gửi lúc này sẽ mất dấu / mất chữ.
            if (e.isComposing || e.keyCode === 229 || input.dataset.composing === '1') return;

            e.preventDefault();
            if (sendBtn.disabled) return;
            closeEmoji();
            if (typeof form.requestSubmit === 'function') {
                form.requestSubmit(sendBtn);
            } else {
                form.dispatchEvent(new Event('submit', { cancelable: true, bubbles: true }));
            }
        });

        // Một số IME không set isComposing kịp; khoá cờ trong lúc soạn cho chắc.
        input.addEventListener('compositionstart', function () {
            input.dataset.composing = '1';
        });
        input.addEventListener('compositionend', function () {
            delete input.dataset.composing;
            autoGrow();
            refresh();
        });

        input.addEventListener('focus', function () {
            if (meta) meta.classList.add('is-visible');
        });
        input.addEventListener('blur', function () {
            if (meta) meta.classList.remove('is-visible');
            saveDraft();
        });

        if (emojiBtn) {
            emojiBtn.addEventListener('click', function (e) {
                e.preventDefault();
                toggleEmoji();
            });
        }

        var onDocumentClick = function (e) {
            if (!emojiPanel || emojiPanel.hidden) return;
            if (field.contains(e.target)) return;
            closeEmoji();
        };
        document.addEventListener('click', onDocumentClick);

        // Mode bot/human được set từ bên ngoài qua thuộc tính disabled của textarea
        // -> tự đồng bộ trạng thái nút gửi mà không cần sửa code mode hiện có.
        var observer = new MutationObserver(function () {
            refresh();
            if (!input.disabled) restoreDraft();
            autoGrow();
        });
        observer.observe(input, { attributes: true, attributeFilter: ['disabled'] });

        window.addEventListener('beforeunload', saveDraft);

        /* ---------- API ---------- */
        api.form = form;
        api.input = input;
        api.sendBtn = sendBtn;

        api.refresh = refresh;
        api.autoGrow = autoGrow;
        api.saveDraft = saveDraft;
        api.clearDraft = clearDraft;

        api.setValue = function (value) {
            input.value = value == null ? '' : String(value);
            autoGrow();
            refresh();
            saveDraft();
        };

        api.clear = function () {
            input.value = '';
            input.style.height = '';
            input.style.overflowY = 'hidden';
            autoGrow();
            refresh();
            clearDraft();
        };

        api.focus = function () {
            if (!input.disabled) input.focus();
        };

        api.setSending = function (sending) {
            form.classList.toggle('is-sending', !!sending);
            if (sending) {
                sendBtn.disabled = true;
                closeEmoji();
            }
            refresh();
        };

        api.destroy = function () {
            observer.disconnect();
            document.removeEventListener('click', onDocumentClick);
            window.removeEventListener('beforeunload', saveDraft);
        };

        api.insertText = insertAtCaret;
        api.closePopovers = closeEmoji;
        api.elements = { form: form, input: input, sendBtn: sendBtn, field: field, composer: composer };

        restoreDraft();
        autoGrow();
        refresh();

        // Plugin (quick reply, đính kèm...) đăng ký qua ChatComposer.use()
        PLUGINS.forEach(function (plugin) {
            try {
                plugin(api);
            } catch (err) {
                if (window.console) window.console.error('[composer] plugin error', err);
            }
        });

        return api;
    }

    function mount(root) {
        var scope = root || document;
        var forms = scope.querySelectorAll ? scope.querySelectorAll('form[data-composer]') : [];

        // Bỏ controller của form đã bị thay thế (dashboard render lại chat panel).
        CONTROLLERS = CONTROLLERS.filter(function (ctrl) {
            if (document.contains(ctrl.form)) return true;
            // Panel bị thay bằng innerHTML nên không có blur -> lưu nháp thủ công.
            ctrl.saveDraft();
            ctrl.destroy();
            return false;
        });

        Array.prototype.forEach.call(forms, function (form) {
            if (form.dataset.composerReady === '1' && document.contains(form)) return;
            var ctrl = createController(form);
            if (!ctrl) return;
            form.dataset.composerReady = '1';
            CONTROLLERS.push(ctrl);
        });

        return CONTROLLERS;
    }

    function get(el) {
        var form = el && el.closest ? el.closest('form[data-composer]') : null;
        if (form) {
            for (var i = 0; i < CONTROLLERS.length; i++) {
                if (CONTROLLERS[i].form === form) return CONTROLLERS[i];
            }
            var ctrl = createController(form);
            if (ctrl) {
                form.dataset.composerReady = '1';
                CONTROLLERS.push(ctrl);
            }
            return ctrl;
        }
        return CONTROLLERS.length ? CONTROLLERS[CONTROLLERS.length - 1] : null;
    }

    window.ChatComposer = {
        mount: mount,
        get: get,
        /** Đăng ký plugin; chạy cho cả composer đã mount và sẽ mount sau. */
        use: function (plugin) {
            if (typeof plugin !== 'function') return;
            PLUGINS.push(plugin);
            CONTROLLERS.forEach(function (ctrl) {
                try {
                    plugin(ctrl);
                } catch (err) {
                    if (window.console) window.console.error('[composer] plugin error', err);
                }
            });
        },
        refreshAll: function () {
            CONTROLLERS.forEach(function (ctrl) {
                ctrl.refresh();
                ctrl.autoGrow();
            });
        }
    };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', function () { mount(document); });
    } else {
        mount(document);
    }
})();
