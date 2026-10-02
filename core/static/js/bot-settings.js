/** Trang Cấu hình bot: chọn bot, sửa prompt, xem trước ngữ cảnh bot sẽ nhận. */
(function () {
    'use strict';

    const page = document.getElementById('botPage');
    if (!page) return;

    const ui = window.CfgUI;
    const canManage = page.dataset.canManage === '1';
    const byId = (id) => document.getElementById(id);

    let bots = ui.readJsonScript('botsData') || [];
    let currentId = bots.length ? bots[0].id : null;

    const select = byId('botSelect');
    const nameInput = byId('botName');
    const channelInput = byId('botChannel');
    const activeInput = byId('botActive');
    const promptInput = byId('botPrompt');
    const promptCount = byId('promptCount');
    const meta = byId('botMeta');
    const list = byId('botList');

    const current = () => bots.find((bot) => bot.id === currentId) || null;

    function renderCount() {
        promptCount.textContent = String(promptInput.value.length).replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    }

    function renderForm() {
        const bot = current();
        if (!bot) return;
        nameInput.value = bot.name;
        channelInput.value = bot.channel;
        activeInput.checked = bot.is_active;
        promptInput.value = bot.prompt;
        renderCount();
        meta.textContent = `${bot.document_count} tài liệu (${bot.document_ready} sẵn sàng)`;
    }

    function renderSelect() {
        select.replaceChildren();
        bots.forEach((bot) => {
            select.appendChild(ui.el('option', {
                text: `${bot.name} · ${bot.channel_label}${bot.is_active ? '' : ' (đang tắt)'}`,
                attrs: { value: bot.id },
            }));
        });
        select.value = currentId || '';
    }

    function renderList() {
        list.replaceChildren();
        if (!bots.length) {
            list.appendChild(ui.el('div', { className: 'cfg-empty', text: 'Chưa có bot nào.' }));
            return;
        }
        bots.forEach((bot) => {
            const info = ui.el('div', {});
            info.appendChild(ui.el('h3', { text: bot.name }));
            info.appendChild(ui.el('p', {
                text: `${bot.channel_label} · ${bot.prompt_length} ký tự prompt · ${bot.document_count} tài liệu`,
            }));

            const tag = ui.el('span', {
                className: `cfg-tag ${bot.is_active ? 'cfg-tag--ok' : 'cfg-tag--muted'}`,
                text: bot.is_active ? 'Hoạt động' : 'Đang tắt',
            });
            const openBtn = ui.el('button', {
                className: 'cfg-btn cfg-btn--sm',
                text: 'Chỉnh',
                attrs: { type: 'button' },
            });
            openBtn.addEventListener('click', () => {
                currentId = bot.id;
                select.value = bot.id;
                renderForm();
                promptInput.focus();
            });

            const side = ui.el('div', { className: 'cfg-btn-row', children: [tag, openBtn] });
            list.appendChild(ui.el('div', { className: 'cfg-item cfg-item--row', children: [info, side] }));
        });
    }

    function refresh() {
        renderSelect();
        renderForm();
        renderList();
    }

    function upsertBot(bot) {
        const index = bots.findIndex((item) => item.id === bot.id);
        if (index >= 0) bots[index] = bot;
        else bots.push(bot);
        currentId = bot.id;
        refresh();
    }

    select.addEventListener('change', () => {
        currentId = select.value;
        renderForm();
    });
    promptInput.addEventListener('input', renderCount);

    if (canManage) {
        byId('saveBotBtn').addEventListener('click', async (event) => {
            const bot = current();
            if (!bot) return;
            const payload = await ui.run(event.currentTarget, () => ui.post(
                `/api_dashboard/bot/${bot.id}/update/`,
                {
                    name: nameInput.value.trim(),
                    channel: channelInput.value,
                    is_active: activeInput.checked,
                    prompt: promptInput.value,
                },
            ));
            if (payload) upsertBot(payload.bot);
        });

        byId('deleteBotBtn').addEventListener('click', async (event) => {
            const bot = current();
            if (!bot) return;
            if (!ui.confirmAction(`Xoá bot “${bot.name}”? Tài liệu gắn với bot này cũng bị xoá.`)) return;
            const payload = await ui.run(event.currentTarget, () => ui.post(`/api_dashboard/bot/${bot.id}/delete/`));
            if (payload) {
                bots = bots.filter((item) => item.id !== bot.id);
                currentId = bots.length ? bots[0].id : null;
                refresh();
            }
        });

        const modal = ui.bindModal(byId('newBotModal'));
        byId('newBotBtn').addEventListener('click', (event) => modal.open(event.currentTarget));
        byId('createBotBtn').addEventListener('click', async (event) => {
            const payload = await ui.run(event.currentTarget, () => ui.post('/api_dashboard/bot/create/', {
                name: byId('newBotName').value.trim(),
                channel: byId('newBotChannel').value,
            }));
            if (payload) {
                byId('newBotName').value = '';
                modal.close();
                upsertBot(payload.bot);
            }
        });

        const persona = byId('personaSuggestion');
        if (persona) {
            byId('usePersonaBtn').addEventListener('click', () => {
                promptInput.value = persona.textContent.trim();
                renderCount();
                ui.notify('info', 'Đã chèn gợi ý. Nhớ bấm Lưu cấu hình.');
            });
            byId('appendPersonaBtn').addEventListener('click', () => {
                const existing = promptInput.value.trim();
                promptInput.value = existing
                    ? `${existing}\n\n${persona.textContent.trim()}`
                    : persona.textContent.trim();
                renderCount();
                ui.notify('info', 'Đã chèn vào cuối prompt. Nhớ bấm Lưu cấu hình.');
            });
        }
    }

    byId('previewBtn').addEventListener('click', async (event) => {
        const bot = current();
        if (!bot) return;
        const question = byId('previewQuestion').value.trim();
        const payload = await ui.run(
            event.currentTarget,
            () => ui.post(`/api_dashboard/bot/${bot.id}/preview/`, { question }),
            'Đã dựng ngữ cảnh.',
        );
        const box = byId('previewResult');
        box.replaceChildren();
        if (!payload) return;

        box.appendChild(ui.el('div', {
            className: 'cfg-tag-list',
            children: [
                ui.el('span', { className: 'cfg-tag cfg-tag--info', text: `${payload.length} ký tự` }),
                ui.el('span', {
                    className: `cfg-tag ${payload.has_documents ? 'cfg-tag--ok' : 'cfg-tag--warn'}`,
                    text: payload.has_documents ? 'Có nạp tài liệu' : 'Không có tài liệu khớp',
                }),
            ],
        }));
        box.appendChild(ui.el('pre', {
            className: 'cfg-pre',
            text: payload.instructions || 'Bot chưa có prompt và chưa có tài liệu nào khớp câu hỏi này.',
            attrs: { style: 'margin-top:10px' },
        }));
    });

    refresh();
})();
