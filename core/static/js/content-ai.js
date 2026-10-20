/**
 * Nút "AI soạn" trong /bai-viet/ (data-ai-kind="article|topics|descriptions|faq|ads|fanpage").
 *
 * Bấm -> POST /bai-viet/ai/ nhận run_id -> hỏi /bai-viet/ai/<id>/ mỗi 3 giây tới khi xong.
 * Việc tạo nội dung mới (bài, chủ đề, bài Fanpage) thì chuyển trang khi xong; gợi ý
 * (description, FAQ, quảng cáo) thì hiện tại chỗ để người dùng chọn chèn vào bài.
 * Mọi chữ từ AI gán bằng textContent, không bao giờ innerHTML.
 */
(function () {
    'use strict';

    var buttons = document.querySelectorAll('[data-ai-kind]');
    if (!buttons.length) return;

    var statusEl = document.getElementById('aiStatus');
    var resultsEl = document.getElementById('aiResults');
    var token = (document.querySelector('[name="csrfmiddlewaretoken"]') || {}).value || readCookie('csrftoken');
    var busy = false;

    function readCookie(name) {
        var m = document.cookie.match('(?:^|; )' + name + '=([^;]*)');
        return m ? decodeURIComponent(m[1]) : '';
    }

    function el(tag, cls, text) {
        var n = document.createElement(tag);
        if (cls) n.className = cls;
        if (text != null) n.textContent = text;
        return n;
    }

    function status(text, state) {
        if (!statusEl) return;
        statusEl.hidden = !text;
        statusEl.dataset.state = state || '';
        statusEl.textContent = text || '';
    }

    function copyButton(text) {
        var b = el('button', 'cfg-btn cfg-btn--sm', 'Sao chép');
        b.type = 'button';
        b.addEventListener('click', function () {
            (navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject())
                .then(function () { b.textContent = 'Đã chép ✓'; }, function () { b.textContent = 'Không chép được'; });
        });
        return b;
    }

    function claimsList(claims) {
        if (!claims || !claims.length) return null;
        var ul = el('ul', 'ae-checks ai-claims-inline');
        claims.forEach(function (c) {
            var li = el('li', 'ae-check is-warn');
            li.appendChild(el('b', null, c.reason));
            li.appendChild(el('span', null, '“…' + c.text + '…”'));
            ul.appendChild(li);
        });
        return ul;
    }

    function showResult(kind, out) {
        if (!resultsEl) return;
        resultsEl.textContent = '';
        var editor = window.aeEditor;
        if (kind === 'descriptions') {
            out.options.forEach(function (o) {
                var card = el('div', 'ai-result');
                card.appendChild(el('p', null, o.text));
                var row = el('div', 'ai-result__row');
                row.appendChild(el('span', 'cfg-hint', o.length + ' ký tự'));
                if (editor) {
                    var use = el('button', 'cfg-btn cfg-btn--sm cfg-btn--primary', 'Dùng mô tả này');
                    use.type = 'button';
                    use.addEventListener('click', function () { editor.setField('description', o.text); });
                    row.appendChild(use);
                }
                card.appendChild(row);
                resultsEl.appendChild(card);
            });
        } else if (kind === 'faq') {
            var card = el('div', 'ai-result');
            out.items.forEach(function (i) {
                card.appendChild(el('b', null, i.q));
                card.appendChild(el('p', null, i.a));
            });
            var warn = claimsList(out.claims);
            if (warn) card.appendChild(warn);
            if (editor) {
                var add = el('button', 'cfg-btn cfg-btn--sm cfg-btn--primary', 'Thêm khối FAQ này vào cuối bài');
                add.type = 'button';
                add.addEventListener('click', function () {
                    editor.addBlock({ type: 'faq', items: out.items });
                    add.disabled = true; add.textContent = 'Đã thêm — nhớ bấm Lưu';
                });
                card.appendChild(add);
            }
            resultsEl.appendChild(card);
        } else if (kind === 'fanpage_idea') {
            var target = document.getElementById('fpMessage');
            out.posts.forEach(function (post) {
                var card = el('div', 'ai-result');
                card.appendChild(el('span', 'cfg-tag cfg-tag--info', post.angle || 'Phiên bản'));
                card.appendChild(el('p', null, post.text));
                var warn = claimsList(post.claims);
                if (warn) card.appendChild(warn);
                if (target) {
                    var use = el('button', 'cfg-btn cfg-btn--sm cfg-btn--primary', 'Dùng bài này');
                    use.type = 'button';
                    use.addEventListener('click', function () {
                        target.value = post.text;
                        target.dispatchEvent(new Event('input', { bubbles: true }));
                        target.focus();
                        target.scrollIntoView({ behavior: 'smooth', block: 'center' });
                    });
                    card.appendChild(use);
                }
                resultsEl.appendChild(card);
            });
        } else if (kind === 'ads') {
            resultsEl.appendChild(el('p', 'cfg-hint', 'Dán vào Ads Manager. Nhóm: ' + out.audience));
            out.ads.forEach(function (a) {
                var card = el('div', 'ai-result');
                card.appendChild(el('span', 'cfg-tag cfg-tag--info', a.angle || 'Mẫu'));
                [['Văn bản chính', a.primary_text], ['Tiêu đề', a.headline], ['Mô tả', a.description]].forEach(function (pair) {
                    if (!pair[1]) return;
                    var row = el('div', 'ai-result__field');
                    row.appendChild(el('span', 'cfg-label', pair[0]));
                    row.appendChild(el('p', null, pair[1]));
                    row.appendChild(copyButton(pair[1]));
                    card.appendChild(row);
                });
                var warn = claimsList(a.claims);
                if (warn) card.appendChild(warn);
                resultsEl.appendChild(card);
            });
        }
    }

    function poll(url, kind, button) {
        window.fetch(url, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
            .then(function (r) { return r.json(); })
            .then(function (data) {
                if (data.status === 'running') {
                    setTimeout(function () { poll(url, kind, button); }, 3000);
                    return;
                }
                busy = false;
                button.disabled = false;
                if (data.status === 'failed') {
                    status(data.error || 'AI lỗi.', 'error');
                    return;
                }
                status('Xong · chi phí ' + data.cost_usd.toFixed(4) + ' USD · tháng này ' + data.budget.spent + '/' + data.budget.budget + ' USD', 'ok');
                if (data.redirect) { window.location.href = data.redirect; return; }
                showResult(kind, data.output);
            })
            .catch(function () { setTimeout(function () { poll(url, kind, button); }, 5000); });
    }

    var LABELS = {
        article: 'AI đang viết bài (thường 1–2 phút)…', topics: 'AI đang nghĩ chủ đề…',
        descriptions: 'AI đang viết mô tả…', faq: 'AI đang viết FAQ…', ads: 'AI đang viết quảng cáo…',
        fanpage: 'AI đang viết 3 bài Fanpage…', fanpage_idea: 'AI đang viết 3 phiên bản…'
    };

    Array.prototype.forEach.call(buttons, function (button) {
        button.addEventListener('click', function () {
            if (busy) return;
            var kind = button.dataset.aiKind;
            var payload = { kind: kind };
            if (button.dataset.aiTopic) payload.topic_id = Number(button.dataset.aiTopic);
            if (button.dataset.aiArticle) payload.article_id = Number(button.dataset.aiArticle);
            (button.dataset.aiFields || '').split(',').filter(Boolean).forEach(function (pair) {
                var parts = pair.split(':');
                var node = document.getElementById(parts[1]);
                if (node) payload[parts[0]] = node.value;
            });

            busy = true;
            button.disabled = true;
            status(LABELS[kind] || 'AI đang làm…', 'busy');
            window.fetch('/bai-viet/ai/', {
                method: 'POST', credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': token, Accept: 'application/json' },
                body: JSON.stringify(payload)
            }).then(function (r) { return r.json(); })
              .then(function (data) {
                  if (!data.ok) throw new Error(data.error || 'Không chạy được.');
                  poll(data.status_url, kind, button);
              })
              .catch(function (err) {
                  busy = false;
                  button.disabled = false;
                  status(err.message, 'error');
              });
        });
    });
})();
