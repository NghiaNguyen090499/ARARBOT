/**
 * Câu trả lời nhanh cho composer — plugin của ChatComposer.
 *
 * Cách dùng của nhân viên (giống lệnh nhanh trong Zalo/Messenger cho page):
 *  - Gõ "/" đầu ô chat -> hiện danh sách mẫu, gõ tiếp để lọc.
 *  - ↑/↓ chọn, Enter hoặc Tab chèn, Esc đóng.
 *  - Bấm nút ⚡ để mở toàn bộ danh sách.
 *  - "Lưu mẫu mới" lưu nội dung đang gõ thành mẫu của công ty.
 *
 * Placeholder hỗ trợ: {ten_khach} -> tên khách hàng của hội thoại đang mở.
 */
(function () {
    'use strict';

    if (!window.ChatComposer) return;

    var LIST_URL = '/api_dashboard/canned/';
    var SAVE_URL = '/api_dashboard/canned/save/';
    var TRIGGER_RE = /^\/([\p{L}\p{N}_-]*)$/u;

    var cache = null;
    var pendingLoad = null;

    function request(url, options) {
        if (window.ARAR && typeof window.ARAR.api === 'function') {
            return window.ARAR.api(url, options);
        }
        return window.fetch(url, options).then(function (res) {
            return res.json().then(function (data) {
                if (!res.ok) {
                    var err = new Error((data && data.error) || res.statusText);
                    err.data = data;
                    throw err;
                }
                return data;
            });
        });
    }

    function loadItems(force) {
        if (cache && !force) return Promise.resolve(cache);
        if (pendingLoad && !force) return pendingLoad;

        pendingLoad = request(LIST_URL, { method: 'GET', credentials: 'same-origin' })
            .then(function (data) {
                cache = (data && data.items) || [];
                pendingLoad = null;
                return cache;
            })
            .catch(function (err) {
                pendingLoad = null;
                if (window.console) window.console.warn('[quickreply] không tải được danh sách', err);
                cache = cache || [];
                return cache;
            });
        return pendingLoad;
    }

    function customerName() {
        var el = document.querySelector('.customer-summary-name');
        var name = el ? (el.textContent || '').trim() : '';
        if (!name || /^User\s/i.test(name)) return 'anh/chị';
        return name;
    }

    function applyPlaceholders(content) {
        return String(content || '').replace(/\{ten_khach\}/g, customerName());
    }

    function normalize(text) {
        return String(text || '')
            .toLowerCase()
            .normalize('NFD')
            .replace(/[\u0300-\u036f]/g, '');
    }

    window.ChatComposer.use(function (api) {
        var input = api.elements.input;
        var field = api.elements.field;
        var form = api.elements.form;
        var quickBtn = form.querySelector('.composer-quick');

        var panel = null;
        var listEl = null;
        var saveForm = null;
        var visible = [];
        var activeIndex = 0;
        var openedByButton = false;

        function isOpen() {
            return panel && !panel.hidden;
        }

        function buildPanel() {
            panel = document.createElement('div');
            panel.className = 'composer-quick-panel';
            panel.hidden = true;
            panel.setAttribute('role', 'listbox');
            panel.setAttribute('aria-label', 'Câu trả lời nhanh');

            var head = document.createElement('div');
            head.className = 'composer-quick-panel__head';
            head.innerHTML = '<span>Câu trả lời nhanh</span><span>↑↓ chọn · Enter chèn</span>';

            listEl = document.createElement('div');
            listEl.className = 'composer-quick-panel__list';

            var foot = document.createElement('div');
            foot.className = 'composer-quick-panel__foot';

            var saveBtn = document.createElement('button');
            saveBtn.type = 'button';
            saveBtn.className = 'composer-quick-save';
            saveBtn.textContent = '+ Lưu nội dung đang gõ thành mẫu';
            saveBtn.addEventListener('click', function () {
                if (!input.value.trim()) {
                    if (window.Toast) window.Toast.error('Hãy gõ nội dung trước khi lưu thành mẫu.');
                    return;
                }
                panel.classList.add('is-saving');
                saveForm.querySelector('input[name="shortcut"]').focus();
            });

            saveForm = document.createElement('div');
            saveForm.className = 'composer-quick-form';
            saveForm.innerHTML =
                '<input name="shortcut" type="text" maxlength="40" placeholder="tu-khoa" ' +
                'aria-label="Từ khoá" autocomplete="off">' +
                '<input name="title" type="text" maxlength="120" placeholder="Tên mẫu" ' +
                'aria-label="Tên mẫu" autocomplete="off">' +
                '<button type="button">Lưu</button>';
            saveForm.querySelector('button').addEventListener('click', submitSave);
            saveForm.addEventListener('keydown', function (e) {
                if (e.key === 'Enter') {
                    e.preventDefault();
                    submitSave();
                } else if (e.key === 'Escape') {
                    e.preventDefault();
                    panel.classList.remove('is-saving');
                    input.focus();
                }
            });

            foot.appendChild(saveBtn);
            foot.appendChild(saveForm);

            panel.appendChild(head);
            panel.appendChild(listEl);
            panel.appendChild(foot);
            field.appendChild(panel);
        }

        function submitSave() {
            var shortcut = saveForm.querySelector('input[name="shortcut"]').value.trim().toLowerCase();
            var title = saveForm.querySelector('input[name="title"]').value.trim();
            var content = input.value.trim();

            if (!shortcut) {
                if (window.Toast) window.Toast.error('Nhập từ khoá cho mẫu (ví dụ: gia).');
                return;
            }

            request(SAVE_URL, {
                method: 'POST',
                credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ shortcut: shortcut, title: title, content: content })
            }).then(function (data) {
                if (!data || !data.ok) throw new Error((data && data.error) || 'Không lưu được mẫu');
                if (window.Toast) window.Toast.success('Đã lưu mẫu /' + shortcut);
                panel.classList.remove('is-saving');
                saveForm.querySelector('input[name="shortcut"]').value = '';
                saveForm.querySelector('input[name="title"]').value = '';
                return loadItems(true).then(function () { render(''); });
            }).catch(function (err) {
                var message = (err.data && err.data.error) || err.message || 'Không lưu được mẫu';
                if (window.Toast) window.Toast.error(message);
            });
        }

        function render(query) {
            var needle = normalize(query);
            visible = (cache || []).filter(function (item) {
                if (!needle) return true;
                return normalize(item.shortcut).indexOf(needle) === 0 ||
                    normalize(item.title).indexOf(needle) >= 0;
            }).slice(0, 50);

            activeIndex = 0;
            listEl.textContent = '';

            if (!visible.length) {
                var empty = document.createElement('div');
                empty.className = 'composer-quick-empty';
                empty.textContent = (cache && cache.length)
                    ? 'Không có mẫu nào khớp.'
                    : 'Chưa có mẫu nào. Gõ nội dung rồi bấm "Lưu nội dung đang gõ thành mẫu".';
                listEl.appendChild(empty);
                return;
            }

            visible.forEach(function (item, index) {
                var row = document.createElement('button');
                row.type = 'button';
                row.className = 'composer-quick-item' + (index === 0 ? ' is-active' : '');
                row.setAttribute('role', 'option');

                var top = document.createElement('span');
                top.className = 'composer-quick-item__top';

                var shortcut = document.createElement('span');
                shortcut.className = 'composer-quick-item__shortcut';
                shortcut.textContent = '/' + item.shortcut;

                var title = document.createElement('span');
                title.className = 'composer-quick-item__title';
                title.textContent = item.title;

                var preview = document.createElement('span');
                preview.className = 'composer-quick-item__preview';
                preview.textContent = item.content;

                top.appendChild(shortcut);
                top.appendChild(title);
                row.appendChild(top);
                row.appendChild(preview);

                row.addEventListener('mouseenter', function () { setActive(index); });
                row.addEventListener('click', function () { choose(index); });
                listEl.appendChild(row);
            });
        }

        function setActive(index) {
            var rows = listEl.querySelectorAll('.composer-quick-item');
            if (!rows.length) return;
            activeIndex = Math.max(0, Math.min(index, rows.length - 1));
            Array.prototype.forEach.call(rows, function (row, i) {
                row.classList.toggle('is-active', i === activeIndex);
            });
            rows[activeIndex].scrollIntoView({ block: 'nearest' });
        }

        function choose(index) {
            var item = visible[typeof index === 'number' ? index : activeIndex];
            if (!item) return;
            var content = applyPlaceholders(item.content);

            // Gõ "/tu-khoa" thì thay cả phần lệnh; mở bằng nút thì chèn tại con trỏ.
            if (!openedByButton && TRIGGER_RE.test(input.value.trim())) {
                api.setValue(content);
            } else {
                api.insertText(content);
            }
            close();
            api.focus();
        }

        function open(query, fromButton) {
            if (input.disabled) return;
            if (!panel) buildPanel();
            openedByButton = !!fromButton;
            loadItems().then(function () {
                if (!panel) return;
                render(query || '');
                panel.hidden = false;
                if (quickBtn) quickBtn.setAttribute('aria-expanded', 'true');
            });
        }

        function close() {
            if (!panel) return;
            panel.hidden = true;
            panel.classList.remove('is-saving');
            if (quickBtn) quickBtn.setAttribute('aria-expanded', 'false');
        }

        input.addEventListener('input', function () {
            var value = input.value;
            if (value.charAt(0) !== '/') {
                if (isOpen() && !openedByButton) close();
                return;
            }
            var match = value.trim().match(TRIGGER_RE);
            if (!match) {
                if (isOpen() && !openedByButton) close();
                return;
            }
            openedByButton = false;
            if (!panel) buildPanel();
            loadItems().then(function () {
                render(match[1]);
                panel.hidden = false;
                if (quickBtn) quickBtn.setAttribute('aria-expanded', 'true');
            });
        });

        // Bắt phím ở pha capture trên form: chạy TRƯỚC handler Enter-to-send của
        // composer.js nên Enter khi bảng đang mở sẽ chèn mẫu chứ không gửi tin.
        form.addEventListener('keydown', function (e) {
            if (!isOpen() || e.target !== input) return;

            if (e.key === 'ArrowDown') {
                e.preventDefault();
                e.stopPropagation();
                setActive(activeIndex + 1);
            } else if (e.key === 'ArrowUp') {
                e.preventDefault();
                e.stopPropagation();
                setActive(activeIndex - 1);
            } else if (e.key === 'Enter' || e.key === 'Tab') {
                if (e.isComposing || e.keyCode === 229) return;
                if (!visible.length) return;
                e.preventDefault();
                e.stopPropagation();
                choose();
            } else if (e.key === 'Escape') {
                e.preventDefault();
                e.stopPropagation();
                close();
            }
        }, true);

        if (quickBtn) {
            quickBtn.addEventListener('click', function (e) {
                e.preventDefault();
                if (isOpen()) close();
                else open('', true);
            });
        }

        document.addEventListener('click', function (e) {
            if (!isOpen()) return;
            if (field.contains(e.target)) return;
            close();
        });
    });
})();
