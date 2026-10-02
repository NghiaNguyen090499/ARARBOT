/**
 * Trang Thiết kế intent: CRUD từng intent, quản lý ví dụ, publish có diff, rollback.
 *
 * Toàn bộ DOM dựng bằng textContent — tên intent và câu ví dụ đến từ người dùng
 * và từ tin nhắn khách thật, không được phép chèn HTML.
 */
(function () {
    'use strict';

    const page = document.getElementById('intentPage');
    if (!page) return;

    const ui = window.CfgUI;
    const canManage = page.dataset.canManage === '1';
    const byId = (id) => document.getElementById(id);

    // Mọi thao tác đều thuộc về một phạm vi: bộ intent mặc định của tài khoản,
    // hoặc bộ riêng của một Page. Gắn phạm vi vào từng request để backend không
    // phải đoán, và để đổi Page giữa chừng không ghi nhầm sang bộ khác.
    const currentPage = new URLSearchParams(window.location.search).get('page') || '';
    const post = (url, data) => ui.post(url, Object.assign({ facebook_page: currentPage }, data || {}));
    const includeGeneral = () => {
        const box = byId('includeGeneral');
        return box ? box.checked : true;
    };

    const initial = ui.readJsonScript('initialCatalog') || { intents: [] };
    let catalog = initial.intents || [];
    let versions = ui.readJsonScript('versionsData') || [];
    let diff = ui.readJsonScript('diffData');

    const ACTION_LABELS = {
        bot_reply: 'Bot trả lời',
        ask_clarification: 'Hỏi thêm thông tin',
        human_handoff: 'Chuyển nhân viên',
        create_lead: 'Tạo cơ hội bán hàng',
        ignore: 'Không phản hồi',
    };

    /* ---------- Thống kê + diff ---------- */

    function renderStats() {
        byId('catalogCount').textContent = catalog.length;
        byId('exampleCount').textContent = catalog.reduce((sum, item) => sum + item.examples.length, 0);
        byId('pendingCount').textContent = diff ? diff.total : 0;
        byId('pendingDetail').textContent = diff && diff.total
            ? `${diff.added.length} thêm · ${diff.changed.length} sửa · ${diff.disabled.length + diff.removed.length} gỡ`
            : 'Không có thay đổi chờ publish';
    }

    /* ---------- Danh sách intent ---------- */

    function intentCard(intent) {
        const info = ui.el('div');
        const head = ui.el('div', { className: 'cfg-tag-list', attrs: { style: 'margin-bottom:6px' } });
        head.appendChild(ui.el('span', {
            className: `cfg-tag ${intent.status === 'published' ? 'cfg-tag--ok' : 'cfg-tag--warn'}`,
            text: intent.status === 'published' ? 'Đang áp dụng' : 'Bản nháp',
        }));
        if (!intent.enabled) head.appendChild(ui.el('span', { className: 'cfg-tag cfg-tag--muted', text: 'Đã tắt' }));
        head.appendChild(ui.el('span', { className: 'cfg-tag', text: ACTION_LABELS[intent.action_type] || intent.action_type }));
        info.appendChild(head);

        info.appendChild(ui.el('h3', { text: intent.name }));
        info.appendChild(ui.el('p', { text: intent.description || 'Chưa có mô tả.' }));

        const meta = ui.el('div', { className: 'cfg-meta' });
        meta.appendChild(ui.el('span', { text: intent.key }));
        meta.appendChild(ui.el('span', {
            text: `${intent.examples.length} ví dụ${intent.examples.length < 5 ? ' (nên có ≥5)' : ''}`,
        }));
        meta.appendChild(ui.el('span', { text: `ngưỡng ${intent.confidence_threshold}` }));
        meta.appendChild(ui.el('span', { text: `ưu tiên ${intent.priority}` }));
        info.appendChild(meta);

        if (intent.examples.length) {
            const examples = ui.el('div', { className: 'cfg-tag-list', attrs: { style: 'margin-top:8px' } });
            intent.examples.slice(0, 4).forEach((text) => {
                examples.appendChild(ui.el('span', { className: 'cfg-tag cfg-tag--info', text }));
            });
            if (intent.examples.length > 4) {
                examples.appendChild(ui.el('span', { className: 'cfg-tag', text: `+${intent.examples.length - 4} câu nữa` }));
            }
            info.appendChild(examples);
        }

        const side = ui.el('div', { className: 'cfg-btn-row', attrs: { style: 'justify-content:flex-end;align-items:flex-start' } });
        if (canManage) {
            const editBtn = ui.el('button', { className: 'cfg-btn cfg-btn--sm', text: 'Sửa', attrs: { type: 'button' } });
            editBtn.addEventListener('click', () => openIntentModal(intent, editBtn));

            const toggleBtn = ui.el('button', {
                className: 'cfg-btn cfg-btn--sm', text: intent.enabled ? 'Tắt' : 'Bật', attrs: { type: 'button' },
            });
            toggleBtn.addEventListener('click', async () => {
                const payload = await ui.run(toggleBtn, () => post(`/api_dashboard/intents/${intent.id}/toggle/`));
                if (payload) applyIntent(payload);
            });

            const deleteBtn = ui.el('button', {
                className: 'cfg-btn cfg-btn--sm cfg-btn--danger', text: 'Xoá', attrs: { type: 'button' },
            });
            deleteBtn.addEventListener('click', async () => {
                if (!ui.confirmAction(`Xoá intent “${intent.name}” cùng toàn bộ ví dụ?`)) return;
                const payload = await ui.run(deleteBtn, () => post(`/api_dashboard/intents/${intent.id}/delete/`));
                if (payload) {
                    catalog = catalog.filter((item) => item.id !== intent.id);
                    diff = payload.diff;
                    renderAll();
                }
            });

            side.append(editBtn, toggleBtn, deleteBtn);
        }

        return ui.el('div', { className: 'cfg-item cfg-item--row', children: [info, side] });
    }

    function renderIntents() {
        const container = byId('intentList');
        if (!container) return;
        const term = (byId('intentFilter').value || '').trim().toLowerCase();
        container.replaceChildren();

        const visible = catalog.filter((intent) => !term
            || intent.name.toLowerCase().includes(term)
            || intent.key.toLowerCase().includes(term));

        if (!visible.length) {
            container.appendChild(ui.el('div', {
                className: 'cfg-empty',
                children: [
                    ui.el('strong', { text: catalog.length ? 'Không có intent nào khớp bộ lọc' : 'Chưa có intent nào' }),
                    document.createTextNode(catalog.length
                        ? 'Thử từ khoá khác.'
                        : 'Chọn một lĩnh vực bên dưới để nạp bộ mẫu, hoặc tự tạo intent đầu tiên.'),
                ],
            }));
            return;
        }
        visible.forEach((intent) => container.appendChild(intentCard(intent)));
    }

    function applyIntent(payload) {
        if (payload.intent) {
            const index = catalog.findIndex((item) => item.id === payload.intent.id);
            if (index >= 0) catalog[index] = payload.intent;
            else catalog.push(payload.intent);
        }
        if (payload.catalog) catalog = payload.catalog.intents;
        if (payload.diff) diff = payload.diff;
        renderAll();
    }

    /* ---------- Phiên bản ---------- */

    function renderVersions() {
        const container = byId('versionList');
        if (!container) return;
        container.replaceChildren();

        if (!versions.length) {
            container.appendChild(ui.el('div', {
                className: 'cfg-empty',
                children: [
                    ui.el('strong', { text: 'Chưa publish lần nào' }),
                    document.createTextNode('Mỗi lần publish tạo một mốc để quay lại khi cần.'),
                ],
            }));
            return;
        }

        versions.forEach((version) => {
            const info = ui.el('div');
            info.appendChild(ui.el('h3', { text: `Phiên bản ${version.version}` }));
            info.appendChild(ui.el('p', { text: version.note || 'Không có ghi chú.' }));
            const meta = ui.el('div', { className: 'cfg-meta' });
            meta.appendChild(ui.el('span', { text: new Date(version.created_at).toLocaleString('vi-VN') }));
            meta.appendChild(ui.el('span', { text: `${version.intent_count} intent` }));
            if (version.created_by) meta.appendChild(ui.el('span', { text: version.created_by }));
            info.appendChild(meta);

            const side = ui.el('div', { className: 'cfg-btn-row', attrs: { style: 'justify-content:flex-end;align-items:flex-start' } });
            if (canManage) {
                const rollbackBtn = ui.el('button', { className: 'cfg-btn cfg-btn--sm', text: 'Khôi phục', attrs: { type: 'button' } });
                rollbackBtn.addEventListener('click', async () => {
                    if (!ui.confirmAction(
                        `Khôi phục catalog về phiên bản ${version.version}? Intent không có trong bản này sẽ bị tắt (không xoá).`
                    )) return;
                    const payload = await ui.run(rollbackBtn, () => post('/api_dashboard/intents/rollback/', { version: version.version }));
                    if (payload) applyIntent(payload);
                });
                side.appendChild(rollbackBtn);
            }

            container.appendChild(ui.el('div', { className: 'cfg-item cfg-item--row', children: [info, side] }));
        });
    }

    function renderAll() {
        renderStats();
        renderIntents();
        renderVersions();
    }

    /* ---------- Modal intent ---------- */

    let intentModal = null;

    function openIntentModal(intent, trigger) {
        byId('intentModalTitle').textContent = intent ? 'Sửa intent' : 'Intent mới';
        byId('intentId').value = intent ? intent.id : '';
        byId('intentName').value = intent ? intent.name : '';
        byId('intentKey').value = intent ? intent.key : '';
        byId('intentKey').disabled = Boolean(intent);
        byId('intentDescription').value = intent ? intent.description : '';
        byId('intentAction').value = intent ? intent.action_type : 'ask_clarification';
        byId('intentThreshold').value = intent ? intent.confidence_threshold : 0.72;
        byId('intentPriority').value = intent ? intent.priority : 100;
        byId('intentEntities').value = intent ? (intent.required_entities || []).join(', ') : '';
        byId('intentExamples').value = intent ? intent.examples.join('\n') : '';
        byId('intentEnabled').checked = intent ? intent.enabled : true;
        intentModal.open(trigger);
    }

    if (canManage) {
        intentModal = ui.bindModal(byId('intentModal'));
        const publishModal = ui.bindModal(byId('publishModal'));

        byId('newIntentBtn').addEventListener('click', (event) => openIntentModal(null, event.currentTarget));

        byId('saveIntentBtn').addEventListener('click', async (event) => {
            const id = byId('intentId').value;
            const previous = id ? catalog.find((item) => item.id === id) : null;
            const examples = byId('intentExamples').value.split('\n').map((line) => line.trim()).filter(Boolean);
            const url = id ? `/api_dashboard/intents/${id}/update/` : '/api_dashboard/intents/create/';

            const payload = await ui.run(event.currentTarget, () => post(url, {
                key: byId('intentKey').value.trim(),
                name: byId('intentName').value.trim(),
                description: byId('intentDescription').value.trim(),
                action_type: byId('intentAction').value,
                confidence_threshold: Number(byId('intentThreshold').value),
                priority: Number(byId('intentPriority').value),
                required_entities: byId('intentEntities').value.split(',').map((item) => item.trim()).filter(Boolean),
                enabled: byId('intentEnabled').checked,
                examples,
            }));
            if (!payload) return;

            // Ví dụ bị gỡ khỏi ô nhập phải xoá thật, nếu không sửa xong vẫn còn câu cũ.
            const removed = previous ? previous.examples.filter((text) => !examples.includes(text)) : [];
            if (removed.length) {
                const cleaned = await ui.run(null, () => post(
                    `/api_dashboard/intents/${payload.intent.id}/examples/`, { remove: removed },
                ), `Đã lưu intent và gỡ ${removed.length} ví dụ.`);
                if (cleaned) Object.assign(payload, cleaned);
            }

            intentModal.close();
            applyIntent(payload);
        });

        byId('publishBtn').addEventListener('click', (event) => {
            const box = byId('publishDiff');
            box.replaceChildren();
            if (!diff || !diff.total) {
                box.appendChild(ui.el('p', {
                    className: 'cfg-note cfg-note--warn',
                    text: 'Không có thay đổi nào so với bản đã publish. Publish lại chỉ tạo thêm một mốc phiên bản.',
                }));
            } else {
                box.appendChild(ui.el('p', {
                    className: 'cfg-note',
                    text: `Bot sẽ nhận phiên bản v${diff.next_version} với ${diff.total} thay đổi.`,
                }));
                [
                    ['Thêm mới', diff.added, 'cfg-tag--ok'],
                    ['Sửa đổi', diff.changed, 'cfg-tag--info'],
                    ['Tắt đi', diff.disabled, 'cfg-tag--muted'],
                    ['Đã xoá', diff.removed, 'cfg-tag--danger'],
                ].forEach(([label, items, className]) => {
                    if (!items.length) return;
                    const group = ui.el('div', { attrs: { style: 'margin-top:10px' } });
                    group.appendChild(ui.el('p', { className: 'cfg-label', text: `${label} (${items.length})` }));
                    const tags = ui.el('div', { className: 'cfg-tag-list', attrs: { style: 'margin-top:5px' } });
                    items.forEach((name) => tags.appendChild(ui.el('span', { className: `cfg-tag ${className}`, text: name })));
                    group.appendChild(tags);
                    box.appendChild(group);
                });
            }
            publishModal.open(event.currentTarget);
        });

        byId('confirmPublishBtn').addEventListener('click', async (event) => {
            const payload = await ui.run(event.currentTarget, () => post('/api_dashboard/intents/publish/', {
                note: byId('publishNote').value.trim(),
            }));
            if (payload) {
                publishModal.close();
                byId('publishNote').value = '';
                versions = payload.versions;
                applyIntent(payload);
            }
        });

        const scopeGrid = byId('scopeGrid');
        if (scopeGrid) {
            scopeGrid.addEventListener('click', (event) => {
                const button = event.target.closest('button[data-page]');
                if (!button || button.getAttribute('aria-pressed') === 'true') return;
                // Nạp lại trang thay vì đổi tại chỗ: catalog, danh sách phiên bản
                // và diff đều thuộc về phạm vi, đổi hết cùng lúc mới nhất quán.
                const url = new URL(window.location.href);
                if (button.dataset.page) url.searchParams.set('page', button.dataset.page);
                else url.searchParams.delete('page');
                window.location.assign(url.toString());
            });
        }

        byId('industryGrid').querySelectorAll('button').forEach((button) => {
            button.addEventListener('click', async () => {
                if (!ui.confirmAction(
                    'Nạp bộ intent mẫu của lĩnh vực này? Intent của lĩnh vực cũ sẽ được lưu trữ, '
                    + 'còn intent bạn tự viết và ví dụ đã thêm vẫn giữ nguyên.'
                )) return;
                const payload = await ui.run(button, () => post('/api_dashboard/intents/apply-pack/', {
                    slug: button.dataset.slug,
                    include_general: includeGeneral(),
                }));
                if (!payload) return;
                if ((payload.retired || []).length) {
                    ui.notify('info', `Đã lưu trữ ${payload.retired.length} intent của lĩnh vực cũ.`);
                }
                byId('industryGrid').querySelectorAll('button').forEach((other) => {
                    other.setAttribute('aria-pressed', String(other === button));
                });
                applyIntent(payload);
            });
        });

        byId('generateBtn').addEventListener('click', async (event) => {
            const payload = await ui.run(event.currentTarget, () => post('/api_dashboard/intents/generate/', {
                business_description: byId('businessDescription').value.trim(),
                include_general: includeGeneral(),
            }), 'Đã có gợi ý.');
            const box = byId('suggestionResult');
            box.replaceChildren();
            if (!payload) return;

            box.appendChild(ui.el('p', {
                className: 'cfg-note',
                text: `Gợi ý lĩnh vực: ${payload.domain_label} — ${payload.intents.length} intent mẫu.`,
            }));
            const saveBtn = ui.el('button', {
                className: 'cfg-btn cfg-btn--primary',
                text: 'Lưu bộ intent gợi ý này',
                attrs: { type: 'button', style: 'margin-top:10px' },
            });
            saveBtn.addEventListener('click', async () => {
                const saved = await ui.run(saveBtn, () => post('/api_dashboard/intents/save/', payload));
                if (saved) applyIntent(saved);
            });
            box.appendChild(saveBtn);
        });
    }

    /* ---------- Playground ---------- */

    byId('intentFilter').addEventListener('input', renderIntents);

    byId('testBtn').addEventListener('click', async (event) => {
        const payload = await ui.run(event.currentTarget, () => post('/api_dashboard/intents/test/', {
            text: byId('testText').value,
        }), 'Đã phân tích.');

        const box = byId('testResult');
        box.replaceChildren();
        if (!payload) return;

        if (!payload.matched) {
            box.appendChild(ui.el('p', {
                className: 'cfg-note cfg-note--warn',
                text: 'Không intent nào khớp. Thêm câu này làm ví dụ cho intent phù hợp để lần sau bot hiểu.',
            }));
            return;
        }

        box.appendChild(ui.el('div', {
            className: 'cfg-result',
            children: [
                ui.el('div', {
                    className: 'cfg-tag-list',
                    children: [
                        ui.el('span', { className: 'cfg-tag cfg-tag--ok', text: payload.intent.name }),
                        ui.el('span', {
                            className: `cfg-tag ${payload.above_threshold ? 'cfg-tag--ok' : 'cfg-tag--warn'}`,
                            text: `tự tin ${payload.confidence}${payload.above_threshold ? '' : ' (dưới ngưỡng)'}`,
                        }),
                    ],
                }),
                ui.el('div', {
                    className: 'cfg-meter',
                    children: [ui.el('span', { attrs: { style: `width:${Math.round(payload.confidence * 100)}%` } })],
                }),
                ui.el('p', { className: 'cfg-hint', text: `Gần nhất với ví dụ: “${payload.closest_example}”` }),
            ],
        }));

        const others = payload.ranking.slice(1).filter((item) => item.score > 0);
        if (others.length) {
            box.appendChild(ui.el('p', { className: 'cfg-label', text: 'Ứng viên xếp sau', attrs: { style: 'margin-top:12px' } }));
            const tags = ui.el('div', { className: 'cfg-tag-list', attrs: { style: 'margin-top:6px' } });
            others.forEach((item) => {
                tags.appendChild(ui.el('span', { className: 'cfg-tag', text: `${item.intent.name} · ${item.confidence}` }));
            });
            box.appendChild(tags);
        }
    });

    renderAll();
})();
