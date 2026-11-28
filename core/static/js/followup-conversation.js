'use strict';

/** Khối "Nhắc lại" ở trang chi tiết hội thoại Facebook (core/followup_views.py). */
(function (window, document) {
  var card = document.getElementById('followupCard');
  if (!card) return;

  var session = card.dataset.session;
  var url = '/api_dashboard/conversations/' + encodeURIComponent(session) + '/followup/';
  var els = {
    status: document.getElementById('followupStatus'),
    cancel: document.getElementById('followupCancel'),
    nudge: document.getElementById('followupNudge'),
    queue: document.getElementById('followupOpenQueue'),
    optOut: document.getElementById('followupOptOut')
  };

  function call(method, body) {
    var headers = { Accept: 'application/json' };
    if (method !== 'GET') {
      var node = document.querySelector('[name=csrfmiddlewaretoken]');
      var cookie = document.cookie.match(/(?:^|; )csrftoken=([^;]*)/);
      headers['X-CSRFToken'] = (node && node.value) || (cookie ? decodeURIComponent(cookie[1]) : '');
      headers['Content-Type'] = 'application/json';
    }
    return window.fetch(url, {
      method: method, credentials: 'same-origin', headers: headers,
      body: body ? JSON.stringify(body) : undefined
    }).then(function (res) {
      return res.json().then(function (data) {
        if (!res.ok || data.ok === false) throw new Error((data && data.error) || 'Yêu cầu thất bại');
        return data;
      });
    });
  }

  function fmt(iso) {
    return iso ? new Date(iso).toLocaleString('vi-VN', { hour: '2-digit', minute: '2-digit', day: '2-digit', month: '2-digit' }) : '';
  }

  function render(data) {
    var latest = data.latest;
    var text;
    els.optOut.checked = !!data.opt_out;
    els.cancel.hidden = true;
    els.queue.hidden = true;
    els.nudge.hidden = !data.enabled || data.opt_out;

    if (!data.enabled) {
      text = 'Nhắc lại đang tắt cho Page này.';
    } else if (data.opt_out) {
      text = 'Đã đánh dấu không nhắc khách này.';
    } else if (!latest) {
      text = 'Chưa có lần nhắc nào. Khách im lặng khoảng 23 giờ thì bot mới xét.';
    } else if (latest.status === 'scheduled') {
      text = 'Sẽ xét nhắc lúc ' + fmt(latest.due_at) + '.';
      els.cancel.hidden = false;
      els.nudge.hidden = true;
    } else if (latest.status === 'pending_review') {
      text = 'Chờ duyệt' + (latest.group_label ? ' (' + latest.group_label + ')' : '')
        + ' — phải gửi trước ' + fmt(latest.hard_deadline) + '.';
      els.cancel.hidden = false;
      els.queue.hidden = false;
      els.nudge.hidden = true;
    } else if (latest.status === 'sent') {
      text = 'Đã nhắc lúc ' + fmt(latest.sent_at)
        + (latest.customer_replied_at ? ' — khách đã trả lời.' : ' — khách chưa trả lời.');
    } else {
      text = latest.status_label + (latest.reason_text ? ': ' + latest.reason_text : '') + '.';
    }
    els.status.textContent = text;
  }

  function act(body, busyText) {
    els.status.textContent = busyText;
    return call('POST', body).then(render).catch(function (err) {
      els.status.textContent = err.message;
      window.setTimeout(load, 4000);
    });
  }

  function load() {
    call('GET').then(render).catch(function () { els.status.textContent = 'Không tải được trạng thái nhắc lại.'; });
  }

  els.cancel.addEventListener('click', function () { act({ action: 'cancel' }, 'Đang huỷ…'); });
  els.nudge.addEventListener('click', function () { act({ action: 'nudge' }, 'Bot đang đọc lại hội thoại…'); });
  els.optOut.addEventListener('change', function () {
    act({ action: 'opt_out', value: els.optOut.checked }, 'Đang lưu…');
  });

  load();
})(window, document);
