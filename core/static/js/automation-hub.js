/**
 * Trang Automation: builder điều kiện/hành động, playbook, mô phỏng, nhãn.
 *
 * Form được dựng từ `schemaData` (do `core/automation.py` sinh ra) chứ không
 * hardcode danh sách trường — thêm điều kiện hay hành động mới ở backend là UI
 * tự có, không phải sửa file này.
 */
(function () {
    'use strict';

    const page = document.getElementById('automationPage');
    if (!page) return;

    const ui = window.CfgUI;
    const canManage = page.dataset.canManage === '1';
    const byId = (id) => document.getElementById(id);

    let rules = ui.readJsonScript('rulesData') || [];
    let labels = ui.readJsonScript('labelsData') || [];
    const schema = ui.readJsonScript('schemaData') || { fields: [], operators: [], actions: [] };

    const operatorNeedsValue = (key) => {
        const operator = schema.operators.find((item) => item.key === key);
        return !operator || operator.needs_value;
    };

    /* ---------- Danh sách luật ---------- */

    function renderRules() {
        const container = byId('ruleList');
        container.replaceChildren();

        if (!rules.length) {
            container.appendChild(ui.el('div', {
                className: 'cfg-empty',
                children: [
                    ui.el('strong', { text: 'Chưa có luật nào' }),
                    document.createTextNode('Bắt đầu từ một playbook bên dưới, hoặc tạo luật riêng từ nút “Luật mới”.'),
                ],
            }));
            return;
        }

        rules.forEach((rule) => {
            const info = ui.el('div');
            info.appendChild(ui.el('h3', { text: rule.name }));
            info.appendChild(ui.el('p', { text: rule.summary }));
            const meta = ui.el('div', { className: 'cfg-meta' });
            meta.appendChild(ui.el('span', { text: rule.trigger_label }));
            meta.appendChild(ui.el('span', { text: `ưu tiên ${rule.priority}` }));
            meta.appendChild(ui.el('span', { text: `đã chạy ${rule.run_count} lần` }));
            if (rule.stop_after_match) meta.appendChild(ui.el('span', { text: 'dừng luật sau' }));
            info.appendChild(meta);

            const side = ui.el('div', { className: 'cfg-btn-row', attrs: { style: 'justify-content:flex-end;align-items:flex-start' } });
            side.appendChild(ui.el('span', {
                className: `cfg-tag ${rule.is_active ? 'cfg-tag--ok' : 'cfg-tag--muted'}`,
                text: rule.is_active ? 'Đang bật' : 'Đang tắt',
            }));

            if (canManage) {
                const editBtn = ui.el('button', { className: 'cfg-btn cfg-btn--sm', text: 'Sửa', attrs: { type: 'button' } });
                editBtn.addEventListener('click', () => openRuleModal(rule, editBtn));

                const toggleBtn = ui.el('button', {
                    className: 'cfg-btn cfg-btn--sm',
                    text: rule.is_active ? 'Tắt' : 'Bật',
                    attrs: { type: 'button' },
                });
                toggleBtn.addEventListener('click', async () => {
                    const payload = await ui.run(toggleBtn, () => ui.post(`/api_dashboard/automation/rules/${rule.id}/toggle/`));
                    if (payload) replaceRule(payload.rule);
                });

                const deleteBtn = ui.el('button', {
                    className: 'cfg-btn cfg-btn--sm cfg-btn--danger', text: 'Xoá', attrs: { type: 'button' },
                });
                deleteBtn.addEventListener('click', async () => {
                    if (!ui.confirmAction(`Xoá luật “${rule.name}”?`)) return;
                    const payload = await ui.run(deleteBtn, () => ui.post(`/api_dashboard/automation/rules/${rule.id}/delete/`));
                    if (payload) {
                        rules = rules.filter((item) => item.id !== rule.id);
                        renderRules();
                    }
                });

                side.append(editBtn, toggleBtn, deleteBtn);
            }

            container.appendChild(ui.el('div', { className: 'cfg-item cfg-item--row', children: [info, side] }));
        });
    }

    function replaceRule(rule) {
        const index = rules.findIndex((item) => item.id === rule.id);
        if (index >= 0) rules[index] = rule;
        else rules.push(rule);
        rules.sort((a, b) => a.priority - b.priority || a.name.localeCompare(b.name));
        renderRules();
    }

    /* ---------- Builder điều kiện / hành động ---------- */

    function conditionRow(condition) {
        const row = ui.el('div', { className: 'cfg-row' });

        const fieldSelect = ui.el('select', { attrs: { 'aria-label': 'Trường' } });
        schema.fields.forEach((field) => {
            fieldSelect.appendChild(ui.el('option', { text: field.label, attrs: { value: field.key } }));
        });

        const opSelect = ui.el('select', { attrs: { 'aria-label': 'Phép so sánh' } });
        schema.operators.forEach((operator) => {
            opSelect.appendChild(ui.el('option', { text: operator.label, attrs: { value: operator.key } }));
        });

        const valueInput = ui.el('input', { attrs: { type: 'text', placeholder: 'Giá trị', 'aria-label': 'Giá trị' } });
        const removeBtn = ui.el('button', { className: 'cfg-btn cfg-btn--sm', text: '✕', attrs: { type: 'button', 'aria-label': 'Xoá điều kiện' } });
        removeBtn.addEventListener('click', () => row.remove());

        if (condition) {
            fieldSelect.value = condition.field;
            opSelect.value = condition.op;
            valueInput.value = condition.value || '';
        }
        const syncValue = () => { valueInput.disabled = !operatorNeedsValue(opSelect.value); };
        opSelect.addEventListener('change', syncValue);
        syncValue();

        row.append(fieldSelect, opSelect, valueInput, removeBtn);
        row.dataset.role = 'condition';
        return row;
    }

    function actionRow(action) {
        const row = ui.el('div', { className: 'cfg-row cfg-row--action' });

        const typeSelect = ui.el('select', { attrs: { 'aria-label': 'Hành động' } });
        schema.actions.forEach((spec) => {
            typeSelect.appendChild(ui.el('option', { text: spec.label, attrs: { value: spec.key } }));
        });

        const paramWrap = ui.el('div');
        const removeBtn = ui.el('button', { className: 'cfg-btn cfg-btn--sm', text: '✕', attrs: { type: 'button', 'aria-label': 'Xoá hành động' } });
        removeBtn.addEventListener('click', () => row.remove());

        function renderParams(values) {
            paramWrap.replaceChildren();
            const spec = schema.actions.find((item) => item.key === typeSelect.value);
            (spec ? spec.fields : []).forEach((field) => {
                let input;
                if (field.type === 'choice') {
                    input = ui.el('select');
                    (field.choices || []).forEach(([value, label]) => {
                        input.appendChild(ui.el('option', { text: label, attrs: { value } }));
                    });
                } else if (field.type === 'label') {
                    input = ui.el('input', { attrs: { type: 'text', list: 'labelOptions', placeholder: field.label } });
                } else {
                    input = ui.el('input', { attrs: { type: field.type === 'url' ? 'url' : 'text', placeholder: field.label } });
                }
                input.dataset.param = field.key;
                if (values && values[field.key] !== undefined) input.value = values[field.key];
                paramWrap.appendChild(input);
            });
        }

        if (action) typeSelect.value = action.type;
        renderParams(action);
        typeSelect.addEventListener('change', () => renderParams(null));

        row.append(typeSelect, paramWrap, removeBtn);
        row.dataset.role = 'action';
        return row;
    }

    function collectConditions() {
        return Array.from(byId('conditionRows').children).map((row) => {
            const [field, op, value] = row.querySelectorAll('select, input');
            return { field: field.value, op: op.value, value: value.disabled ? '' : value.value.trim() };
        });
    }

    function collectActions() {
        return Array.from(byId('actionRows').children).map((row) => {
            const action = { type: row.querySelector('select').value };
            row.querySelectorAll('[data-param]').forEach((input) => {
                action[input.dataset.param] = input.value.trim();
            });
            return action;
        });
    }

    /* ---------- Modal luật ---------- */

    let ruleModal = null;

    function openRuleModal(rule, trigger) {
        byId('ruleModalTitle').textContent = rule ? 'Sửa luật' : 'Luật mới';
        byId('ruleId').value = rule ? rule.id : '';
        byId('ruleName').value = rule ? rule.name : '';
        byId('ruleDescription').value = rule ? rule.description : '';
        byId('ruleTrigger').value = rule ? rule.trigger : 'message_in';
        byId('rulePriority').value = rule ? rule.priority : 100;
        byId('ruleActive').checked = rule ? rule.is_active : true;
        byId('ruleStop').checked = rule ? rule.stop_after_match : false;

        const conditions = byId('conditionRows');
        conditions.replaceChildren();
        (rule ? rule.conditions : []).forEach((condition) => conditions.appendChild(conditionRow(condition)));

        const actions = byId('actionRows');
        actions.replaceChildren();
        const actionList = rule ? rule.actions : [];
        if (actionList.length) actionList.forEach((action) => actions.appendChild(actionRow(action)));
        else actions.appendChild(actionRow(null));

        ruleModal.open(trigger);
    }

    if (canManage) {
        ruleModal = ui.bindModal(byId('ruleModal'));
        const labelModal = ui.bindModal(byId('labelModal'));

        byId('newRuleBtn').addEventListener('click', (event) => openRuleModal(null, event.currentTarget));
        byId('addConditionBtn').addEventListener('click', () => byId('conditionRows').appendChild(conditionRow(null)));
        byId('addActionBtn').addEventListener('click', () => byId('actionRows').appendChild(actionRow(null)));

        byId('saveRuleBtn').addEventListener('click', async (event) => {
            const id = byId('ruleId').value;
            const url = id
                ? `/api_dashboard/automation/rules/${id}/update/`
                : '/api_dashboard/automation/rules/create/';
            const payload = await ui.run(event.currentTarget, () => ui.post(url, {
                name: byId('ruleName').value.trim(),
                description: byId('ruleDescription').value.trim(),
                trigger: byId('ruleTrigger').value,
                priority: Number(byId('rulePriority').value) || 100,
                is_active: byId('ruleActive').checked,
                stop_after_match: byId('ruleStop').checked,
                conditions: collectConditions(),
                actions: collectActions(),
            }));
            if (payload) {
                ruleModal.close();
                replaceRule(payload.rule);
            }
        });

        page.querySelectorAll('[data-playbook]').forEach((button) => {
            button.addEventListener('click', async () => {
                const payload = await ui.run(
                    button,
                    () => ui.post('/api_dashboard/automation/playbook/', { slug: button.dataset.playbook }),
                );
                if (payload) replaceRule(payload.rule);
            });
        });

        /* ---------- Nhãn ---------- */
        function openLabelModal(label, trigger) {
            byId('labelModalTitle').textContent = label ? 'Sửa nhãn' : 'Nhãn mới';
            byId('labelId').value = label ? label.id : '';
            byId('labelName').value = label ? label.name : '';
            byId('labelKeywords').value = label ? (label.keywords || []).join(', ') : '';
            byId('labelPriority').value = label ? label.priority : 0;
            byId('labelActive').checked = label ? label.is_active : true;
            byId('labelDescription').value = label ? label.description : '';
            labelModal.open(trigger);
        }

        byId('newLabelBtn').addEventListener('click', (event) => openLabelModal(null, event.currentTarget));
        byId('saveLabelBtn').addEventListener('click', async (event) => {
            const id = byId('labelId').value;
            const url = id
                ? `/api_dashboard/automation/labels/${id}/update/`
                : '/api_dashboard/automation/labels/create/';
            const payload = await ui.run(event.currentTarget, () => ui.post(url, {
                name: byId('labelName').value.trim(),
                description: byId('labelDescription').value.trim(),
                keywords: byId('labelKeywords').value.split(',').map((item) => item.trim()).filter(Boolean),
                priority: Number(byId('labelPriority').value) || 0,
                is_active: byId('labelActive').checked,
            }));
            if (payload) {
                labelModal.close();
                const index = labels.findIndex((item) => item.id === payload.label.id);
                if (index >= 0) labels[index] = payload.label;
                else labels.push(payload.label);
                renderLabels();
            }
        });

        window.openLabelModal = openLabelModal;
    }

    function renderLabels() {
        const container = byId('labelList');
        container.replaceChildren();

        // Datalist để ô "Gắn nhãn" trong builder gợi ý đúng nhãn đang có.
        let datalist = byId('labelOptions');
        if (!datalist) {
            datalist = ui.el('datalist', { attrs: { id: 'labelOptions' } });
            document.body.appendChild(datalist);
        }
        datalist.replaceChildren();
        labels.forEach((label) => datalist.appendChild(ui.el('option', { attrs: { value: label.name } })));

        if (!labels.length) {
            container.appendChild(ui.el('div', {
                className: 'cfg-empty',
                children: [
                    ui.el('strong', { text: 'Chưa có nhãn nào' }),
                    document.createTextNode('Nhãn giúp lọc hội thoại theo nhu cầu khách và là đích cho hành động “Gắn nhãn”.'),
                ],
            }));
            return;
        }

        labels.forEach((label) => {
            const info = ui.el('div');
            info.appendChild(ui.el('h3', { text: label.name }));
            info.appendChild(ui.el('p', {
                text: label.keywords.length ? label.keywords.join(', ') : 'Chưa có từ khoá nhận diện.',
            }));

            const side = ui.el('div', { className: 'cfg-btn-row', attrs: { style: 'justify-content:flex-end;align-items:flex-start' } });
            side.appendChild(ui.el('span', {
                className: `cfg-tag ${label.is_active ? 'cfg-tag--ok' : 'cfg-tag--muted'}`,
                text: label.is_active ? 'Đang dùng' : 'Tắt',
            }));

            if (canManage) {
                const editBtn = ui.el('button', { className: 'cfg-btn cfg-btn--sm', text: 'Sửa', attrs: { type: 'button' } });
                editBtn.addEventListener('click', () => window.openLabelModal(label, editBtn));
                const deleteBtn = ui.el('button', {
                    className: 'cfg-btn cfg-btn--sm cfg-btn--danger', text: 'Xoá', attrs: { type: 'button' },
                });
                deleteBtn.addEventListener('click', async () => {
                    if (!ui.confirmAction(`Xoá nhãn “${label.name}”?`)) return;
                    const payload = await ui.run(deleteBtn, () => ui.post(`/api_dashboard/automation/labels/${label.id}/delete/`));
                    if (payload) {
                        labels = labels.filter((item) => item.id !== label.id);
                        renderLabels();
                    }
                });
                side.append(editBtn, deleteBtn);
            }

            container.appendChild(ui.el('div', { className: 'cfg-item cfg-item--row', children: [info, side] }));
        });
    }

    /* ---------- Mô phỏng ---------- */

    byId('simulateBtn').addEventListener('click', async (event) => {
        const payload = await ui.run(event.currentTarget, () => ui.post('/api_dashboard/automation/simulate/', {
            trigger: byId('simTrigger').value,
            sample: {
                message_text: byId('simText').value,
                channel: byId('simChannel').value,
                customer_phone: byId('simPhone').value.trim(),
                confidence: Number(byId('simConfidence').value),
            },
        }), 'Đã chạy thử.');

        const box = byId('simulateResult');
        box.replaceChildren();
        if (!payload) return;

        const applied = payload.rules.filter((rule) => rule.applies);
        box.appendChild(ui.el('p', {
            className: applied.length ? 'cfg-note' : 'cfg-note cfg-note--warn',
            text: applied.length
                ? `${applied.length} luật sẽ chạy với tình huống này.`
                : 'Không luật nào khớp. Kiểm tra lại điều kiện hoặc sự kiện đã chọn.',
        }));

        payload.rules.forEach((rule) => {
            const children = [
                ui.el('div', {
                    className: 'cfg-tag-list',
                    children: [
                        ui.el('span', {
                            className: `cfg-tag ${rule.applies ? 'cfg-tag--ok' : 'cfg-tag--muted'}`,
                            text: rule.applies ? 'Sẽ chạy' : (rule.matched ? 'Khớp nhưng không chạy' : 'Không khớp'),
                        }),
                        ui.el('span', { className: 'cfg-tag', text: rule.name }),
                    ],
                }),
            ];
            if (!rule.is_active) {
                children.push(ui.el('p', { className: 'cfg-hint', text: 'Luật đang tắt.' }));
            } else if (rule.matched && !rule.applies) {
                children.push(ui.el('p', { className: 'cfg-hint', text: 'Điều kiện khớp nhưng luật gắn với sự kiện khác.' }));
            }
            box.appendChild(ui.el('div', { className: 'cfg-result', attrs: { style: 'margin-top:10px' }, children }));
        });
    });

    renderRules();
    renderLabels();
})();
