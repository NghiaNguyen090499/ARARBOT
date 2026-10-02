/**
 * Chat thread v2 — dùng chung cho trang chi tiết hội thoại và panel chat dashboard.
 *
 * Tham chiếu Facebook Messenger / Zalo OA:
 *  1. Nút "N tin nhắn mới" nổi ở góc khi đang cuộn lên xem lịch sử — bấm là
 *     nhảy về đáy, không còn mất dấu tin mới.
 *  2. Bubble optimistic: tin của nhân viên hiện ngay với trạng thái
 *     "Đang gửi…" -> "✓ Đã gửi", lỗi thì đánh dấu đỏ và trả nội dung về ô nhập.
 *  3. Typing indicator: thấy nhân viên khác đang trả lời cùng hội thoại
 *     (tránh 2 người trả lời trùng một khách).
 *
 * API:
 *   ChatThread.mount(root)
 *   ChatThread.scrollToBottom(smooth)
 *   var h = ChatThread.addPending({ text: '...', previewUrl: 'blob:...' })
 *   h.confirm(messageFromServer) | h.fail('lý do') | h.remove()
 *   ChatThread.setTyping('Minh') | ChatThread.clearTyping()
 */
(function () {
    'use strict';

    var PINNED_THRESHOLD = 80;      // px tính từ đáy vẫn coi là "đang ở đáy"
    var SHOW_FAB_THRESHOLD = 220;   // cuộn lên quá mức này mới hiện nút
    var TYPING_TIMEOUT = 6000;
    var FAILED_BUBBLE_TTL = 6000;

    var PANELS = [];
    var tempSeq = 0;

    function isPinned(scroller) {
        if (!scroller) return true;
        return (scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight) < PINNED_THRESHOLD;
    }

    function buildFab() {
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'chat-jump-latest';
        btn.setAttribute('aria-label', 'Xuống tin nhắn mới nhất');
        btn.innerHTML =
            '<span class="chat-jump-latest__label"></span>' +
            '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" ' +
            'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
            '<path d="M6 9l6 6 6-6"/></svg>';
        return btn;
    }

    function createPanel(panelEl) {
        var scroller = panelEl.querySelector('.message-scroll');
        if (!scroller) return null;

        var panel = {
            el: panelEl,
            scroller: scroller,
            unread: 0,
            typingTimer: null
        };

        var fab = panelEl.querySelector('.chat-jump-latest');
        if (!fab) {
            fab = buildFab();
            panelEl.appendChild(fab);
        }
        panel.fab = fab;
        panel.label = fab.querySelector('.chat-jump-latest__label');

        function renderFab() {
            var pinned = isPinned(scroller);
            var scrolledUp = (scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight) > SHOW_FAB_THRESHOLD;
            var show = panel.unread > 0 || scrolledUp;

            fab.classList.toggle('is-visible', show && !pinned);
            fab.classList.toggle('has-unread', panel.unread > 0);
            if (panel.label) {
                panel.label.textContent = panel.unread > 0
                    ? (panel.unread === 1 ? '1 tin nhắn mới' : panel.unread + ' tin nhắn mới')
                    : '';
            }
            fab.setAttribute('aria-label', panel.unread > 0
                ? panel.unread + ' tin nhắn mới, xuống cuối'
                : 'Xuống tin nhắn mới nhất');
        }
        panel.renderFab = renderFab;

        panel.jump = function () {
            panel.unread = 0;
            scroller.scrollTo({ top: scroller.scrollHeight, behavior: 'smooth' });
            renderFab();
        };

        fab.addEventListener('click', panel.jump);

        scroller.addEventListener('scroll', function () {
            if (isPinned(scroller)) panel.unread = 0;
            renderFab();
        }, { passive: true });

        // Đếm tin mới khi người dùng đang đọc lịch sử. Chỉ tính node được thêm ở
        // CUỐI danh sách — tin cũ do lazy-load được prepend nên không tính.
        panel.observer = new MutationObserver(function (mutations) {
            var added = 0;
            mutations.forEach(function (m) {
                Array.prototype.forEach.call(m.addedNodes, function (node) {
                    if (node.nodeType !== 1 || !node.classList.contains('message')) return;
                    if (node.classList.contains('is-pending')) return;   // tin mình vừa gửi
                    if (node !== scroller.lastElementChild) return;      // tin cũ prepend
                    added += 1;
                });
            });
            if (!added) return;
            if (!isPinned(scroller)) panel.unread += added;
            renderFab();
        });
        panel.observer.observe(scroller, { childList: true });

        // Composer cao lên/thấp xuống -> đẩy nút nổi lên cho khỏi bị che
        var composer = panelEl.querySelector('.composer');
        if (composer && typeof ResizeObserver === 'function') {
            panel.resizeObserver = new ResizeObserver(function (entries) {
                var h = entries[0] && entries[0].contentRect ? entries[0].contentRect.height : 0;
                panelEl.style.setProperty('--composer-h', Math.round(h) + 'px');
            });
            panel.resizeObserver.observe(composer);
        } else if (composer) {
            panelEl.style.setProperty('--composer-h', composer.offsetHeight + 'px');
        }

        panel.destroy = function () {
            if (panel.observer) panel.observer.disconnect();
            if (panel.resizeObserver) panel.resizeObserver.disconnect();
            if (panel.typingTimer) window.clearTimeout(panel.typingTimer);
        };

        renderFab();
        return panel;
    }

    function activePanel() {
        for (var i = PANELS.length - 1; i >= 0; i--) {
            if (document.contains(PANELS[i].el)) return PANELS[i];
        }
        return null;
    }

    function mount(root) {
        var scope = root || document;

        PANELS = PANELS.filter(function (panel) {
            if (document.contains(panel.el) && document.contains(panel.scroller)) return true;
            panel.destroy();
            return false;
        });

        var candidates = [];
        if (scope.classList && scope.classList.contains('chat-panel')) candidates.push(scope);
        if (scope.querySelectorAll) {
            Array.prototype.push.apply(candidates, scope.querySelectorAll('.chat-panel'));
        }

        candidates.forEach(function (el) {
            var known = PANELS.some(function (p) { return p.el === el && document.contains(p.scroller); });
            if (known) return;
            PANELS = PANELS.filter(function (p) {
                if (p.el !== el) return true;
                p.destroy();
                return false;
            });
            var panel = createPanel(el);
            if (panel) PANELS.push(panel);
        });

        return PANELS;
    }

    function scrollToBottom(smooth) {
        var panel = activePanel();
        if (!panel) return;
        panel.unread = 0;
        panel.scroller.scrollTo({
            top: panel.scroller.scrollHeight,
            behavior: smooth ? 'smooth' : 'auto'
        });
        panel.renderFab();
    }

    /* ---------------- Bubble optimistic ---------------- */

    function formatTime(date) {
        try {
            return date.toLocaleString('vi-VN');
        } catch (e) {
            return date.toISOString();
        }
    }

    function buildStatus(label, spinning) {
        var status = document.createElement('span');
        status.className = 'message-status';
        if (spinning) {
            var dot = document.createElement('span');
            dot.className = 'message-status__dot';
            status.appendChild(dot);
        }
        status.appendChild(document.createTextNode(label));
        return status;
    }

    function confirmPendingElement(el, message) {
        var id = message && message.id ? String(message.id) : '';
        if (id) {
            el.setAttribute('data-message-id', id);
            if (typeof window.registerDisplayedMessageId === 'function') {
                window.registerDisplayedMessageId(id);
            }
        }
        el.classList.remove('is-pending');
        el.classList.add('is-sent');

        var progress = el.querySelector('.message-upload-progress');
        if (progress) progress.remove();

        var time = el.querySelector('.message-time');
        if (time) {
            var ts = message && message.ts ? new Date(message.ts) : new Date();
            time.textContent = '';
            time.appendChild(document.createTextNode(formatTime(ts) + ' '));
            time.appendChild(buildStatus('✓ Đã gửi', false));
        }
    }

    /**
     * Tin nhắn vừa nhận qua WebSocket có phải chính tin mình vừa gửi không?
     *
     * Server broadcast WebSocket TRƯỚC khi trả HTTP response, nên tin có thể về
     * trước lúc bubble optimistic kịp nhận id thật. Nếu không nhận diện ở đây
     * thì cùng một tin sẽ hiện hai bubble.
     */
    function claimPending(message) {
        if (!message || message.direction !== 'out') return false;
        var panel = activePanel();
        if (!panel) return false;

        var pendings = panel.scroller.querySelectorAll('.message.is-pending');
        if (!pendings.length) return false;

        var attachments = Array.isArray(message.attachments) ? message.attachments : [];
        var wantsImage = attachments.length > 0 || message.type === 'image';
        var text = String(message.text || '').trim();

        for (var i = 0; i < pendings.length; i++) {
            var el = pendings[i];
            var isImageBubble = !!el.querySelector('.message-upload-preview');
            if (wantsImage !== isImageBubble) continue;

            if (!wantsImage) {
                var bubble = el.querySelector('.message-bubble');
                var bubbleText = bubble ? String(bubble.textContent || '').trim() : '';
                if (bubbleText !== text) continue;
            }

            confirmPendingElement(el, message);
            return true;
        }
        return false;
    }

    function addPending(options) {
        options = options || {};
        var panel = activePanel();
        if (!panel) return null;

        // Xoá placeholder "chưa có tin nhắn" nếu đang hiện
        var empty = panel.scroller.querySelector('.thread-empty');
        if (empty) empty.remove();

        tempSeq += 1;
        var tempId = 'pending_' + Date.now() + '_' + tempSeq;

        var wrap = document.createElement('div');
        wrap.className = 'message out agent is-pending';
        wrap.setAttribute('data-temp-id', tempId);

        var content = document.createElement('div');
        content.className = 'message-content';

        var direction = document.createElement('div');
        direction.className = 'message-direction';
        direction.textContent = options.senderLabel || 'Nhân viên';

        var bubble = document.createElement('div');
        bubble.className = 'message-bubble';

        if (options.previewUrl) {
            var img = document.createElement('img');
            img.className = 'message-upload-preview';
            img.src = options.previewUrl;
            img.alt = options.fileName || 'Ảnh đang gửi';
            bubble.appendChild(img);
            var progress = document.createElement('div');
            progress.className = 'message-upload-progress';
            progress.appendChild(document.createElement('span'));
            bubble.appendChild(progress);
        } else if (options.fileName) {
            bubble.textContent = options.fileName;
        }

        if (options.text) {
            var textEl = document.createElement('div');
            textEl.textContent = options.text;
            bubble.appendChild(textEl);
        }

        var time = document.createElement('div');
        time.className = 'message-time';
        time.appendChild(buildStatus('Đang gửi…', true));

        content.appendChild(direction);
        content.appendChild(bubble);
        content.appendChild(time);
        wrap.appendChild(content);
        panel.scroller.appendChild(wrap);

        panel.unread = 0;
        panel.scroller.scrollTop = panel.scroller.scrollHeight;
        panel.renderFab();

        return {
            el: wrap,
            tempId: tempId,

            /** Gửi thành công: gắn id thật để WebSocket không append trùng. */
            confirm: function (message) {
                if (!wrap.classList.contains('is-pending')) return;  // đã claim từ WS
                confirmPendingElement(wrap, message);
            },

            fail: function (reason) {
                wrap.classList.remove('is-pending');
                wrap.classList.add('is-failed');
                time.textContent = '';
                time.appendChild(buildStatus(reason || 'Gửi lỗi', false));
                window.setTimeout(function () {
                    if (wrap.parentNode) wrap.remove();
                }, FAILED_BUBBLE_TTL);
            },

            remove: function () {
                if (wrap.parentNode) wrap.remove();
            }
        };
    }

    /* ---------------- Typing indicator ---------------- */

    function typingElement(panel) {
        return panel.el.querySelector('.composer-typing');
    }

    function setTyping(name) {
        var panel = activePanel();
        if (!panel) return;
        var el = typingElement(panel);
        if (!el) return;

        var who = String(name || 'Nhân viên khác').slice(0, 40);
        el.textContent = '';
        var text = document.createElement('span');
        text.textContent = who + ' đang trả lời';
        var dots = document.createElement('span');
        dots.className = 'composer-typing__dots';
        dots.innerHTML = '<i></i><i></i><i></i>';
        el.appendChild(text);
        el.appendChild(dots);
        el.hidden = false;

        if (panel.typingTimer) window.clearTimeout(panel.typingTimer);
        panel.typingTimer = window.setTimeout(function () { clearTyping(); }, TYPING_TIMEOUT);
    }

    function clearTyping() {
        var panel = activePanel();
        if (!panel) return;
        var el = typingElement(panel);
        if (el) {
            el.hidden = true;
            el.textContent = '';
        }
        if (panel.typingTimer) {
            window.clearTimeout(panel.typingTimer);
            panel.typingTimer = null;
        }
    }

    window.ChatThread = {
        mount: mount,
        scrollToBottom: scrollToBottom,
        addPending: addPending,
        claimPending: claimPending,
        setTyping: setTyping,
        clearTyping: clearTyping,
        isPinned: function () {
            var panel = activePanel();
            return panel ? isPinned(panel.scroller) : true;
        }
    };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', function () { mount(document); });
    } else {
        mount(document);
    }
})();
