/** Trang Nhận diện ý định: chọn nhiều dòng để duyệt hàng loạt hoặc đẩy thành ví dụ intent. */
(function () {
    'use strict';

    const page = document.getElementById('intentReviewPage');
    if (!page || page.dataset.canManage !== '1') return;

    const ui = window.CfgUI;
    const byId = (id) => document.getElementById(id);

    const bar = byId('bulkBar');
    const selectAll = byId('selectAll');
    const checks = () => Array.from(page.querySelectorAll('.record-check'));
    const selected = () => checks().filter((box) => box.checked).map((box) => box.value);

    function syncBar() {
        const count = selected().length;
        byId('selectedCount').textContent = count;
        bar.hidden = count === 0;
        if (selectAll) {
            const all = checks();
            selectAll.checked = count > 0 && count === all.length;
            selectAll.indeterminate = count > 0 && count < all.length;
        }
    }

    page.addEventListener('change', (event) => {
        if (event.target === selectAll) {
            checks().forEach((box) => { box.checked = selectAll.checked; });
            syncBar();
        } else if (event.target.classList.contains('record-check')) {
            syncBar();
        }
    });

    byId('bulkApplyBtn').addEventListener('click', async (event) => {
        const ids = selected();
        if (!ids.length) return;
        const status = byId('bulkStatus');
        const label = status.options[status.selectedIndex].textContent;
        if (!ui.confirmAction(`Đặt ${ids.length} bản ghi sang “${label}”?`)) return;

        const payload = await ui.run(event.currentTarget, () => ui.post(
            '/api_dashboard/intent-records/bulk-review/',
            { ids, review_status: status.value },
        ));
        if (payload) window.location.reload();
    });

    const promoteBtn = byId('promoteBtn');
    if (promoteBtn) {
        promoteBtn.addEventListener('click', async (event) => {
            const ids = selected();
            if (!ids.length) return;
            const target = byId('promoteIntent');
            const label = target.options[target.selectedIndex].textContent;
            if (!ui.confirmAction(
                `Thêm câu hỏi của ${ids.length} bản ghi làm ví dụ cho intent “${label}”?`
            )) return;

            await ui.run(event.currentTarget, () => ui.post(
                '/api_dashboard/intent-records/promote/',
                { ids, intent_id: target.value },
            ));
        });
    }

    syncBar();
})();
