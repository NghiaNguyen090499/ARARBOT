/** Trang Kho tri thức: thêm nguồn, đọc lại, bật/tắt, xoá, thử truy xuất. */
(function () {
    'use strict';

    const page = document.getElementById('knowledgePage');
    if (!page) return;

    const ui = window.CfgUI;
    const canManage = page.dataset.canManage === '1';
    const byId = (id) => document.getElementById(id);

    /* Nguồn production được Celery xử lý nền. Chỉ poll khi trang thực sự có
       hàng pending; dừng sau một phút để không tạo polling vô hạn. */
    const pendingRows = Array.from(document.querySelectorAll(
        '[data-doc-id][data-processing-status="pending"]',
    ));
    if (pendingRows.length) {
        let attempts = 0;
        const pollPending = async () => {
            attempts += 1;
            let completed = false;
            await Promise.all(pendingRows.map(async (row) => {
                if (!document.contains(row) || row.dataset.processingStatus !== 'pending') return;
                try {
                    const payload = await ui.get(`/api_dashboard/knowledge/${row.dataset.docId}/`);
                    if (payload.document.status !== 'pending') completed = true;
                } catch (error) {
                    // Lỗi mạng tạm thời: giữ nguyên trang và thử lại ở nhịp sau.
                }
            }));
            if (completed) {
                window.location.reload();
                return;
            }
            if (attempts < 20) window.setTimeout(pollPending, 3000);
        };
        window.setTimeout(pollPending, 1500);
    }

    /* --- Thêm nguồn --- */
    if (canManage) {
        const modal = ui.bindModal(byId('addSourceModal'));
        byId('addSourceBtn').addEventListener('click', (event) => modal.open(event.currentTarget));

        const kindButtons = byId('sourceKind').querySelectorAll('button');
        kindButtons.forEach((button) => {
            button.addEventListener('click', () => {
                kindButtons.forEach((other) => other.setAttribute('aria-pressed', String(other === button)));
                document.querySelectorAll('[data-kind-panel]').forEach((panel) => {
                    panel.hidden = panel.dataset.kindPanel !== button.dataset.kind;
                });
            });
        });

        byId('createSourceBtn').addEventListener('click', async (event) => {
            const kind = byId('sourceKind').querySelector('[aria-pressed="true"]').dataset.kind;
            const form = new FormData();
            form.append('name', byId('sourceName').value.trim());
            form.append('description', byId('sourceDescription').value.trim());
            form.append('bot_id', byId('sourceBot').value);

            if (kind === 'file') {
                const file = byId('sourceFile').files[0];
                if (!file) return ui.notify('error', 'Hãy chọn một tệp.');
                form.append('file', file);
            } else if (kind === 'link') {
                const link = byId('sourceLink').value.trim();
                if (!link) return ui.notify('error', 'Hãy dán link Google Sheet hoặc Doc.');
                form.append('file_link', link);
            } else {
                const text = byId('sourceText').value.trim();
                if (!text) return ui.notify('error', 'Hãy nhập nội dung ghi chú.');
                form.append('text', text);
            }

            const payload = await ui.run(
                event.currentTarget,
                () => ui.postForm('/api_dashboard/knowledge/create/', form),
            );
            if (payload) {
                modal.close();
                window.location.reload();
            }
            return undefined;
        });
    }

    /* --- Thao tác trên từng nguồn --- */
    const viewModal = ui.bindModal(byId('viewSourceModal'));

    byId('documentList').addEventListener('click', async (event) => {
        const button = event.target.closest('[data-action]');
        if (!button) return;
        const id = button.dataset.id;
        const row = button.closest('[data-doc-id]');

        if (button.dataset.action === 'view') {
            const payload = await ui.run(button, () => ui.get(`/api_dashboard/knowledge/${id}/`), 'Đã tải nội dung.');
            if (!payload) return;
            const body = byId('viewSourceBody');
            body.replaceChildren();
            body.appendChild(ui.el('p', { className: 'cfg-hint', text: `${payload.document.name} · ${payload.document.char_count} ký tự` }));
            body.appendChild(ui.el('pre', {
                className: 'cfg-pre',
                text: payload.document.extracted_text || 'Chưa trích xuất được nội dung nào.',
                attrs: { style: 'margin-top:10px;max-height:60vh' },
            }));
            viewModal.open(button);
            return;
        }

        if (button.dataset.action === 'reprocess') {
            const payload = await ui.run(button, () => ui.post(`/api_dashboard/knowledge/${id}/reprocess/`));
            if (payload) window.location.reload();
            return;
        }

        if (button.dataset.action === 'toggle') {
            const nextActive = button.dataset.active !== '1';
            const payload = await ui.run(
                button,
                () => ui.post(`/api_dashboard/knowledge/${id}/update/`, { is_active: nextActive }),
                nextActive ? 'Đã bật nguồn.' : 'Đã tắt nguồn.',
            );
            if (payload) window.location.reload();
            return;
        }

        if (button.dataset.action === 'delete') {
            if (!ui.confirmAction(`Xoá nguồn “${button.dataset.name}”? Không khôi phục được.`)) return;
            const payload = await ui.run(button, () => ui.post(`/api_dashboard/knowledge/${id}/delete/`));
            if (payload && row) row.remove();
        }
    });

    /* --- Thử truy xuất --- */
    byId('searchBtn').addEventListener('click', async (event) => {
        const question = byId('searchQuestion').value.trim();
        const payload = await ui.run(
            event.currentTarget,
            () => ui.post('/api_dashboard/knowledge/search/', { question }),
            'Đã truy xuất.',
        );
        const box = byId('searchResult');
        box.replaceChildren();
        if (!payload) return;

        box.appendChild(ui.el('p', {
            className: 'cfg-hint',
            text: `Đã quét ${payload.searched_documents} nguồn, tìm thấy ${payload.hits.length} đoạn khớp.`,
        }));
        if (!payload.hits.length) {
            box.appendChild(ui.el('p', {
                className: 'cfg-note cfg-note--warn',
                text: 'Không đoạn nào khớp. Bot sẽ trả lời chỉ dựa vào prompt — cân nhắc thêm tài liệu cho chủ đề này.',
                attrs: { style: 'margin-top:8px' },
            }));
            return;
        }
        payload.hits.forEach((hit) => {
            box.appendChild(ui.el('div', {
                className: 'cfg-result',
                attrs: { style: 'margin-top:10px' },
                children: [
                    ui.el('div', {
                        className: 'cfg-tag-list',
                        children: [
                            ui.el('span', { className: 'cfg-tag cfg-tag--info', text: hit.document }),
                            ui.el('span', { className: 'cfg-tag', text: `điểm khớp ${hit.score}` }),
                        ],
                    }),
                    ui.el('p', { className: 'cfg-hint', text: hit.excerpt }),
                ],
            }));
        });
    });
})();
