/**
 * Trình soạn bài theo khối cho /bai-viet/<id>/.
 *
 *  - Giữ danh sách khối trong bộ nhớ, ghi ra input ẩn "blocks" (JSON) trước khi gửi form.
 *  - Mỗi lần sửa (debounce 600ms) gửi nội dung lên /bai-viet/kiem-tra/ để chấm SEO.
 *    Quy tắc chấm nằm ở server (core/article_seo.py), JS chỉ hiển thị kết quả.
 *  - Mọi nội dung được gán bằng textContent / value, không bao giờ innerHTML từ dữ liệu.
 */
(function () {
    'use strict';

    var form = document.getElementById('aeForm');
    if (!form) return;

    var LABELS = {
        h2: 'Đề mục H2', h3: 'Đề mục H3', p: 'Đoạn văn', list: 'Danh sách',
        steps: 'Các bước', callout: 'Lưu ý', template: 'Mẫu tin nhắn', faq: 'Hỏi đáp (FAQ)',
        image: 'Ảnh minh hoạ'
    };
    var MEDIA = form.dataset.mediaUrl || '/media/';
    var readonly = form.querySelector('fieldset.ae-main').disabled;
    var container = document.getElementById('aeBlocks');
    var hidden = document.getElementById('aeBlocksInput');
    var blocks = [];
    try { blocks = JSON.parse(document.getElementById('aeInitialBlocks').textContent) || []; } catch (e) { blocks = []; }

    function el(tag, cls, text) {
        var node = document.createElement(tag);
        if (cls) node.className = cls;
        if (text != null) node.textContent = text;
        return node;
    }

    function field(labelText, control) {
        var wrap = el('div', 'cfg-field');
        var label = el('label', null, labelText);
        wrap.appendChild(label);
        wrap.appendChild(control);
        return wrap;
    }

    function input(value, placeholder, onInput, multiline, rows) {
        var node = document.createElement(multiline ? 'textarea' : 'input');
        if (!multiline) node.type = 'text';
        else node.rows = rows || 3;
        node.className = 'cfg-input';
        node.value = value || '';
        if (placeholder) node.placeholder = placeholder;
        node.disabled = readonly;
        node.addEventListener('input', function () { onInput(node.value); changed(); });
        return node;
    }

    function blank(type) {
        if (type === 'list' || type === 'steps') return { type: type, items: [] };
        if (type === 'template') return { type: type, shortcut: '', title: '', text: '', note: '' };
        if (type === 'faq') return { type: type, items: [{ q: '', a: '' }] };
        if (type === 'image') return { type: type, path: '', alt: '', caption: '' };
        return { type: type, text: '' };
    }

    // ---------------------------------------------------------------- ảnh
    function upload(file, statusNode) {
        var data = new FormData();
        data.append('image', file);
        statusNode.textContent = 'Đang tải ' + file.name + '…';
        return window.fetch(form.dataset.uploadUrl, {
            method: 'POST', credentials: 'same-origin',
            headers: { 'X-CSRFToken': token, Accept: 'application/json' },
            body: data
        }).then(function (r) { return r.json().catch(function () { return { ok: false, error: 'Lỗi máy chủ (' + r.status + ').' }; }); })
          .then(function (res) {
              if (!res.ok) throw new Error(res.error || 'Tải ảnh không được.');
              statusNode.textContent = 'Đã tải · ' + res.width + '×' + res.height + ' · ' + Math.round(res.bytes / 1024) + ' KB (WebP)';
              return res;
          })
          .catch(function (err) { statusNode.textContent = err.message; throw err; });
    }

    function renderImage(block, body) {
        var img = el('img', 'ae-img');
        img.alt = '';
        if (block.path) img.src = MEDIA + block.path; else img.hidden = true;
        body.appendChild(img);
        var status = el('span', 'cfg-hint', block.path ? '' : 'Chưa có ảnh. JPG/PNG/WebP, tối đa 8MB — tự nén sang WebP.');
        if (!readonly) {
            var pick = el('label', 'cfg-btn cfg-btn--sm ae-upload', block.path ? 'Đổi ảnh…' : 'Chọn ảnh…');
            var file = document.createElement('input');
            file.type = 'file'; file.accept = 'image/jpeg,image/png,image/webp,image/gif'; file.hidden = true;
            file.addEventListener('change', function () {
                if (!file.files[0]) return;
                upload(file.files[0], status).then(function (res) {
                    block.path = res.path;
                    img.src = res.url; img.hidden = false;
                    pick.firstChild.textContent = 'Đổi ảnh…';
                    changed();
                }, function () {});
            });
            pick.appendChild(file);
            body.appendChild(pick);
        }
        body.appendChild(status);
        body.appendChild(field('Mô tả ảnh (alt) — bắt buộc', input(block.alt, 'Ảnh cho thấy gì, ví dụ: Bot hỏi tình trạng chấn thương trước khi xin số', function (v) { block.alt = v; })));
        body.appendChild(field('Chú thích dưới ảnh (tuỳ chọn)', input(block.caption, '', function (v) { block.caption = v; })));
    }

    function renderFaq(block, body) {
        block.items = block.items && block.items.length ? block.items : [{ q: '', a: '' }];
        block.items.forEach(function (item, i) {
            var row = el('div', 'ae-faq');
            row.appendChild(field('Câu hỏi ' + (i + 1), input(item.q, 'Khách hay hỏi gì?', function (v) { item.q = v; })));
            row.appendChild(field('Trả lời', input(item.a, 'Trả lời ngắn, đúng trọng tâm.', function (v) { item.a = v; }, true, 3)));
            if (!readonly && block.items.length > 1) {
                var del = el('button', 'cfg-btn cfg-btn--sm', 'Xoá câu này');
                del.type = 'button';
                del.addEventListener('click', function () { block.items.splice(i, 1); render(); changed(); });
                row.appendChild(del);
            }
            body.appendChild(row);
        });
        if (!readonly) {
            var add = el('button', 'cfg-btn cfg-btn--sm', '+ Thêm câu hỏi');
            add.type = 'button';
            add.addEventListener('click', function () { block.items.push({ q: '', a: '' }); render(); changed(); });
            body.appendChild(add);
        }
    }

    function render() {
        container.textContent = '';
        if (!blocks.length) container.appendChild(el('div', 'cfg-empty', 'Chưa có khối nào. Thêm đề mục H2 hoặc đoạn văn bên dưới.'));
        blocks.forEach(function (block, index) {
            var card = el('div', 'ae-block ae-block--' + block.type);
            var head = el('div', 'ae-block__head');
            head.appendChild(el('span', 'ae-block__type', LABELS[block.type] || block.type));
            if (!readonly) {
                [['↑', -1, 'Lên'], ['↓', 1, 'Xuống']].forEach(function (spec) {
                    var btn = el('button', 'ae-icon-btn', spec[0]);
                    btn.type = 'button';
                    btn.title = spec[2];
                    btn.disabled = (spec[1] < 0 && index === 0) || (spec[1] > 0 && index === blocks.length - 1);
                    btn.addEventListener('click', function () {
                        var to = index + spec[1];
                        blocks.splice(to, 0, blocks.splice(index, 1)[0]);
                        render(); changed();
                    });
                    head.appendChild(btn);
                });
                var del = el('button', 'ae-icon-btn ae-icon-btn--danger', '✕');
                del.type = 'button';
                del.title = 'Xoá khối';
                del.addEventListener('click', function () {
                    if (!confirm('Xoá khối "' + (LABELS[block.type] || '') + '"?')) return;
                    blocks.splice(index, 1); render(); changed();
                });
                head.appendChild(del);
            }
            card.appendChild(head);

            var body = el('div', 'ae-block__body');
            var t = block.type;
            if (t === 'h2' || t === 'h3') {
                body.appendChild(input(block.text, 'Đề mục', function (v) { block.text = v; }));
            } else if (t === 'p' || t === 'callout') {
                body.appendChild(input(block.text, t === 'p' ? 'Nội dung đoạn văn' : 'Một lưu ý đáng nhớ', function (v) { block.text = v; }, true, t === 'p' ? 5 : 3));
            } else if (t === 'list' || t === 'steps') {
                var area = input((block.items || []).join('\n'), 'Mỗi dòng một ý', function (v) {
                    block.items = v.split('\n').map(function (s) { return s.trim(); }).filter(Boolean);
                }, true, 5);
                body.appendChild(field('Mỗi dòng một ý', area));
            } else if (t === 'template') {
                var grid = el('div', 'cfg-grid cfg-grid--2');
                grid.appendChild(field('Lệnh tắt (không dấu)', input(block.shortcut, 'sdt', function (v) { block.shortcut = v; })));
                grid.appendChild(field('Tên mẫu', input(block.title, 'Xin số điện thoại', function (v) { block.title = v; })));
                body.appendChild(grid);
                body.appendChild(field('Câu mẫu', input(block.text, 'Dạ {ten_khach} để lại số điện thoại giúp em…', function (v) { block.text = v; }, true, 3)));
                body.appendChild(field('Ghi chú cách dùng', input(block.note, 'Vì sao câu này hiệu quả', function (v) { block.note = v; }, true, 2)));
            } else if (t === 'faq') {
                renderFaq(block, body);
            } else if (t === 'image') {
                renderImage(block, body);
            }
            card.appendChild(body);
            container.appendChild(card);
        });
        sync();
    }

    function sync() {
        hidden.value = JSON.stringify(blocks);
    }

    // ---------------------------------------------------------------- SEO
    var checksEl = document.getElementById('aeChecks');
    var scoreEl = document.getElementById('aeScore');
    var wordsEl = document.getElementById('aeWords');
    var publishBtn = document.getElementById('aePublish');
    var timer = null;
    var token = (form.querySelector('[name="csrfmiddlewaretoken"]') || {}).value || '';

    function value(name) {
        var node = form.querySelector('[name="' + name + '"]');
        return node ? node.value : '';
    }

    function payload() {
        return {
            pk: form.dataset.pk || null,
            title: value('title'),
            slug: value('slug'),
            keyword: value('keyword'),
            description: value('description'),
            lead: value('lead'),
            cover_image: value('cover_image'),
            cover_alt: value('cover_alt'),
            related_industries: Array.prototype.map.call(
                form.querySelectorAll('[name="related_industries"]:checked'), function (n) { return n.value; }),
            blocks: blocks
        };
    }

    function scoreClass(score) {
        return score >= 85 ? 'is-good' : (score >= 60 ? 'is-mid' : 'is-low');
    }

    function showReport(report) {
        scoreEl.textContent = report.score;
        scoreEl.className = 'ae-score ' + scoreClass(report.score);
        wordsEl.textContent = report.words;
        checksEl.textContent = '';
        report.items.forEach(function (item) {
            var li = el('li', 'ae-check is-' + item.status + (item.blocking ? ' is-blocking' : ''));
            li.appendChild(el('b', null, item.label));
            li.appendChild(el('span', null, item.detail));
            checksEl.appendChild(li);
        });
        if (publishBtn) publishBtn.disabled = !report.can_publish;
        var serpSlug = document.getElementById('aeSerpSlug');
        if (serpSlug) serpSlug.textContent = report.slug || '…';
    }

    function check() {
        if (!window.fetch) return;
        window.fetch(form.dataset.checkUrl, {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': token, Accept: 'application/json' },
            body: JSON.stringify(payload())
        }).then(function (r) { return r.ok ? r.json() : null; })
          .then(function (data) { if (data && data.ok) showReport(data); })
          .catch(function () { /* mạng chập chờn: giữ bảng kiểm cũ */ });
    }

    function changed() {
        sync();
        updateCounters();
        clearTimeout(timer);
        timer = setTimeout(check, 600);
    }

    function updateCounters() {
        Array.prototype.forEach.call(document.querySelectorAll('[data-count]'), function (node) {
            var target = document.getElementById(node.dataset.count);
            if (target) node.textContent = target.value.length;
        });
        var title = value('title').trim();
        var desc = value('description').trim();
        document.getElementById('aeSerpTitle').textContent = (title || 'Tiêu đề bài') + ' · ARARBOT';
        document.getElementById('aeSerpDesc').textContent = desc || 'Mô tả sẽ hiện ở đây.';
    }

    // ---------------------------------------------------------------- wiring
    Array.prototype.forEach.call(form.querySelectorAll('.ae-main input, .ae-main textarea'), function (node) {
        if (node.closest('#aeBlocks')) return;
        node.addEventListener('input', changed);
        node.addEventListener('change', changed);
    });

    Array.prototype.forEach.call(document.querySelectorAll('[data-add]'), function (btn) {
        btn.addEventListener('click', function () {
            blocks.push(blank(btn.dataset.add));
            render();
            changed();
            var last = container.lastElementChild;
            var first = last && last.querySelector('input, textarea');
            if (first) first.focus();
        });
    });

    // Ảnh bìa
    var coverFile = document.getElementById('aeCoverFile');
    var coverInput = document.getElementById('aeCoverInput');
    var coverImg = document.getElementById('aeCoverImg');
    var coverRemove = document.getElementById('aeCoverRemove');
    var coverStatus = document.getElementById('aeCoverStatus');
    if (coverFile && !readonly) {
        coverFile.addEventListener('change', function () {
            if (!coverFile.files[0]) return;
            upload(coverFile.files[0], coverStatus).then(function (res) {
                coverInput.value = res.url;
                coverImg.src = res.url; coverImg.hidden = false;
                coverRemove.hidden = false;
                dirty = true;
                changed();
            }, function () {});
        });
        coverRemove.addEventListener('click', function () {
            coverInput.value = '';
            coverImg.hidden = true; coverImg.removeAttribute('src');
            coverRemove.hidden = true;
            dirty = true;
            changed();
        });
    }

    var dirty = false;
    form.addEventListener('input', function () { dirty = true; });
    form.addEventListener('submit', function () { sync(); dirty = false; });
    window.addEventListener('beforeunload', function (e) {
        if (dirty && !readonly) { e.preventDefault(); e.returnValue = ''; }
    });

    // Cho content-ai.js chèn kết quả AI vào bài đang soạn (vẫn phải bấm Lưu).
    window.aeEditor = {
        addBlock: function (block) { blocks.push(block); render(); changed(); dirty = true; },
        setField: function (name, val) {
            var node = form.querySelector('[name="' + name + '"]');
            if (!node || readonly) return;
            node.value = val;
            node.dispatchEvent(new Event('input', { bubbles: true }));
            node.focus();
        }
    };

    render();
    updateCounters();
    check();
})();
