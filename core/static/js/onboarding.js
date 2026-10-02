(function (window, document) {
  'use strict';

  document.addEventListener('DOMContentLoaded', function () {
    var page = document.getElementById('onboardingPage');
    var modal = document.getElementById('industryPicker');
    if (!page || !modal) return;

    var panel = modal.querySelector('.ob-modal-panel');
    var openButtons = document.querySelectorAll('[data-open-industry]');
    var closeButtons = modal.querySelectorAll('[data-close-industry]');
    var cards = modal.querySelectorAll('[data-industry]');
    var applyButton = document.getElementById('applyIndustryBtn');
    var statusNode = document.getElementById('industryStatus');
    var apiUrl = page.dataset.industryApi;
    var selectedSlug = '';
    var selectedLabel = '';
    var lastTrigger = null;
    var busy = false;

    function setStatus(message, state) {
      if (!statusNode) return;
      statusNode.textContent = message;
      statusNode.dataset.state = state || '';
    }

    function openPicker(trigger) {
      lastTrigger = trigger || document.activeElement;
      modal.hidden = false;
      document.body.style.overflow = 'hidden';
      window.requestAnimationFrame(function () {
        var current = modal.querySelector('.ob-industry-card.is-current');
        var first = current || modal.querySelector('.ob-industry-card') || modal.querySelector('button');
        if (first) first.focus();
      });
    }

    function closePicker() {
      if (busy) return;
      modal.hidden = true;
      document.body.style.overflow = '';
      if (lastTrigger && typeof lastTrigger.focus === 'function') lastTrigger.focus();
    }

    function chooseCard(card) {
      if (busy) return;
      selectedSlug = card.dataset.industry || '';
      selectedLabel = card.dataset.label || card.textContent.trim();
      cards.forEach(function (item) {
        var selected = item === card;
        item.classList.toggle('is-selected', selected);
        item.setAttribute('aria-selected', selected ? 'true' : 'false');
      });
      if (applyButton) {
        applyButton.disabled = !selectedSlug;
        applyButton.textContent = 'Dùng “' + selectedLabel + '”';
      }
      setStatus('Đã chọn ' + selectedLabel + '. Bộ mẫu chỉ được tạo sau khi bạn xác nhận.', '');
    }

    function applyIndustry() {
      if (!selectedSlug || busy || !applyButton) return;
      busy = true;
      applyButton.disabled = true;
      applyButton.textContent = 'Đang tạo bộ mẫu…';
      panel.setAttribute('aria-busy', 'true');
      setStatus('Đang nạp ý định và câu ví dụ cho ' + selectedLabel + '…', 'loading');

      var request = window.ARAR && window.ARAR.api
        ? window.ARAR.api(apiUrl, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ slug: selectedSlug, starter: true })
          })
        : Promise.reject(new Error('Không thể khởi tạo kết nối tới máy chủ.'));

      request.then(function (result) {
        setStatus(
          'Đã chọn ' + selectedLabel + ' và tạo ' + Number(result.saved || 0)
          + ' tình huống và bot mẫu. Đang cập nhật checklist…',
          'success'
        );
        applyButton.textContent = 'Đã hoàn tất';
        window.setTimeout(function () {
          window.location.replace('/bat-dau/?industry=' + encodeURIComponent(selectedSlug));
        }, 650);
      }).catch(function (error) {
        busy = false;
        panel.removeAttribute('aria-busy');
        applyButton.disabled = false;
        applyButton.textContent = 'Thử lại';
        setStatus(error.message || 'Không thể chọn lĩnh vực. Vui lòng thử lại.', 'error');
      });
    }

    openButtons.forEach(function (button) {
      button.addEventListener('click', function () { openPicker(button); });
    });
    closeButtons.forEach(function (button) {
      button.addEventListener('click', closePicker);
    });
    cards.forEach(function (card) {
      card.addEventListener('click', function () { chooseCard(card); });
    });
    if (applyButton) applyButton.addEventListener('click', applyIndustry);

    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && !modal.hidden) closePicker();
    });
  });
})(window, document);
