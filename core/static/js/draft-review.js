'use strict';

/**
 * Trang duyệt tin.
 *
 * Mục tiêu là thay được thao tác copy-paste, nên bàn phím phải đi hết một vòng:
 * Ctrl+Enter duyệt gửi, j/k đổi tin, Esc bỏ chọn. Duyệt xong tự nhảy sang tin
 * kế tiếp để người trực không phải nhấc tay khỏi bàn phím.
 */
(function (window, document) {
  var root = document.getElementById('draftReviewPage');
  if (!root) return;

  var api = (window.ARAR && window.ARAR.api) || null;
  var toast = window.Toast || { success: function () {}, error: function () {}, info: function () {} };

  var els = {
    list: document.getElementById('draftList'),
    statusFilter: document.getElementById('draftStatusFilter'),
    refresh: document.getElementById('draftRefresh'),
    statOpen: document.getElementById('statOpen'),
    empty: document.getElementById('draftEmpty'),
    panel: document.getElementById('draftPanel'),
    customer: document.getElementById('draftCustomer'),
    channel: document.getElementById('draftChannel'),
    waited: document.getElementById('draftWaited'),
    convLink: document.getElementById('draftConvLink'),
    tags: document.getElementById('draftTags'),
    warning: document.getElementById('draftWarning'),
    thread: document.getElementById('draftThread'),
    text: document.getElementById('draftText'),
    counter: document.getElementById('draftCounter'),
    editedFlag: document.getElementById('draftEditedFlag'),
    reset: document.getElementById('draftReset'),
    reject: document.getElementById('draftReject'),
    approve: document.getElementById('draftApprove')
  };

  var state = {
    drafts: [],
    selectedId: null,
    busy: false,
    pollTimer: null,
    socket: null
  };

  // ---------------------------------------------------------------- helpers

  function request(url, options) {
    if (api) return api(url, options);
    var config = Object.assign({ credentials: 'same-origin', headers: {} }, options || {});
    var method = String(config.method || 'GET').toUpperCase();
    if (method !== 'GET') {
      var node = document.querySelector('[name=csrfmiddlewaretoken]');
      config.headers['X-CSRFToken'] = node ? node.value : '';
    }
    return window.fetch(url, config).then(function (res) {
      return res.json().then(function (data) {
        if (!res.ok) {
          var err = new Error((data && data.error) || 'Yêu cầu thất bại');
          err.data = data;
          throw err;
        }
        return data;
      });
    });
  }

  function waitedLabel(seconds) {
    if (seconds < 60) return 'chờ ' + seconds + ' giây';
    if (seconds < 3600) return 'chờ ' + Math.floor(seconds / 60) + ' phút';
    return 'chờ ' + Math.floor(seconds / 3600) + ' giờ';
  }

  function channelLabel(channel) {
    return { facebook: 'Facebook', zalo: 'Zalo', web: 'Website' }[channel] || channel || '';
  }

  function truncate(text, max) {
    text = (text || '').replace(/\s+/g, ' ').trim();
    return text.length > max ? text.slice(0, max) + '…' : text;
  }

  function currentStatus() {
    return els.statusFilter ? els.statusFilter.value : 'open';
  }

  function selected() {
    return state.drafts.filter(function (d) { return d.id === state.selectedId; })[0] || null;
  }

  // ------------------------------------------------------------------ render

  function renderList() {
    els.list.textContent = '';

    if (!state.drafts.length) {
      var empty = document.createElement('li');
      empty.className = 'dr-list__loading';
      empty.textContent = currentStatus() === 'open'
        ? 'Không có tin nào chờ duyệt.'
        : 'Không có bản ghi nào.';
      els.list.appendChild(empty);
      return;
    }

    state.drafts.forEach(function (draft) {
      var item = document.createElement('li');
      item.className = 'dr-item' + (draft.id === state.selectedId ? ' is-active' : '');
      if (draft.status === 'stale') item.className += ' is-stale';
      item.setAttribute('role', 'option');
      item.setAttribute('tabindex', '0');
      item.setAttribute('aria-selected', draft.id === state.selectedId ? 'true' : 'false');
      item.dataset.draftId = draft.id;

      var head = document.createElement('div');
      head.className = 'dr-item__head';

      var name = document.createElement('span');
      name.className = 'dr-item__name';
      name.textContent = draft.customer_name || draft.session_id;

      var meta = document.createElement('span');
      meta.className = 'dr-item__time';
      meta.textContent = draft.is_open ? waitedLabel(draft.waited_seconds) : draft.status_label;

      head.appendChild(name);
      head.appendChild(meta);

      var ask = document.createElement('p');
      ask.className = 'dr-item__ask';
      ask.textContent = truncate(draft.source_text, 90) || '(khách gửi ảnh hoặc tệp)';

      var reply = document.createElement('p');
      reply.className = 'dr-item__reply';
      reply.textContent = truncate(draft.final_text, 110);

      item.appendChild(head);
      item.appendChild(ask);
      item.appendChild(reply);

      if (draft.status === 'stale') {
        var flag = document.createElement('span');
        flag.className = 'dr-item__flag';
        flag.textContent = 'Khách đã nhắn thêm';
        item.appendChild(flag);
      }

      item.addEventListener('click', function () { select(draft.id); });
      item.addEventListener('keydown', function (event) {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          select(draft.id);
        }
      });

      els.list.appendChild(item);
    });
  }

  function renderTags(draft) {
    els.tags.textContent = '';
    var tags = [];
    if (draft.intent) tags.push({ label: draft.intent, kind: 'info' });
    if (draft.stop_bot) tags.push({ label: 'AI đề nghị chuyển người thật', kind: 'warn' });
    if (!draft.is_open) tags.push({ label: draft.status_label, kind: 'muted' });

    tags.forEach(function (tag) {
      var el = document.createElement('span');
      el.className = 'cfg-tag cfg-tag--' + tag.kind;
      el.textContent = tag.label;
      els.tags.appendChild(el);
    });
  }

  function renderThread(messages) {
    els.thread.textContent = '';
    (messages || []).forEach(function (message) {
      var bubble = document.createElement('div');
      bubble.className = 'dr-msg dr-msg--' + (message.direction === 'in' ? 'in' : 'out');
      bubble.textContent = message.text || '[' + message.type + ']';
      els.thread.appendChild(bubble);
    });
    els.thread.scrollTop = els.thread.scrollHeight;
  }

  function renderWarning(draft) {
    var messages = [];
    if (draft.status === 'stale') {
      messages.push(draft.stale_reason || 'Khách đã nhắn thêm — câu này có thể đã lạc ngữ cảnh.');
    }
    if (draft.window_error) messages.push(draft.window_error);
    if (draft.error) messages.push('Lần gửi trước lỗi: ' + draft.error);

    if (!messages.length) {
      els.warning.hidden = true;
      els.warning.textContent = '';
      return;
    }
    els.warning.hidden = false;
    els.warning.textContent = messages.join(' ');
  }

  function updateCounter() {
    var draft = selected();
    var length = els.text.value.length;
    els.counter.textContent = length + ' / 4000';
    if (draft) {
      var changed = els.text.value.trim() !== (draft.original_text || '').trim();
      els.editedFlag.hidden = !changed;
    }
  }

  function renderDetail(draft, messages) {
    if (!draft) {
      els.panel.hidden = true;
      els.empty.hidden = false;
      return;
    }
    els.empty.hidden = true;
    els.panel.hidden = false;

    els.customer.textContent = draft.customer_name || draft.session_id;
    els.channel.textContent = channelLabel(draft.channel) + (draft.page_name ? ' · ' + draft.page_name : '');
    els.waited.textContent = draft.is_open ? waitedLabel(draft.waited_seconds) : '';
    els.convLink.href = draft.conversation_url;

    renderTags(draft);
    renderWarning(draft);
    renderThread(messages);

    els.text.value = draft.final_text || '';
    els.text.disabled = !draft.is_open;
    els.approve.disabled = !draft.is_open;
    els.reject.disabled = !draft.is_open;
    els.reset.disabled = !draft.is_open;
    updateCounter();

    if (draft.is_open) els.text.focus();
  }

  // ------------------------------------------------------------------ data

  function load(options) {
    options = options || {};
    var url = '/api_dashboard/drafts/?status=' + encodeURIComponent(currentStatus());

    return request(url).then(function (data) {
      state.drafts = (data && data.drafts) || [];

      if (currentStatus() === 'open' && els.statOpen) {
        els.statOpen.textContent = state.drafts.length;
      }

      var stillThere = state.drafts.some(function (d) { return d.id === state.selectedId; });
      if (!stillThere) state.selectedId = null;

      renderList();

      if (!state.selectedId && state.drafts.length && options.autoSelect !== false) {
        select(state.drafts[0].id);
      } else if (!state.drafts.length) {
        renderDetail(null);
      }
    }).catch(function (error) {
      toast.error(error.message || 'Không tải được danh sách nháp.');
    });
  }

  function select(draftId) {
    state.selectedId = draftId;
    renderList();

    var draft = selected();
    if (!draft) {
      renderDetail(null);
      return;
    }

    // Vẽ ngay bằng dữ liệu đã có rồi mới bổ sung lịch sử hội thoại, để bấm
    // chọn không phải chờ mạng.
    renderDetail(draft, []);

    request('/api_dashboard/drafts/' + draftId + '/').then(function (data) {
      if (state.selectedId !== draftId) return;
      renderDetail(data.draft, data.messages);
    }).catch(function () { /* đã hiển thị bản rút gọn, không cần báo lỗi */ });
  }

  function selectNext() {
    if (!state.drafts.length) {
      renderDetail(null);
      return;
    }
    select(state.drafts[0].id);
  }

  function move(step) {
    if (!state.drafts.length) return;
    var index = state.drafts.findIndex(function (d) { return d.id === state.selectedId; });
    var next = Math.max(0, Math.min(state.drafts.length - 1, (index < 0 ? 0 : index) + step));
    select(state.drafts[next].id);
  }

  // --------------------------------------------------------------- actions

  function approve() {
    var draft = selected();
    if (!draft || state.busy) return;

    var text = els.text.value.trim();
    if (!text) {
      toast.error('Nội dung gửi đi đang trống.');
      return;
    }

    state.busy = true;
    els.approve.disabled = true;

    request('/api_dashboard/drafts/' + draft.id + '/approve/', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: text })
    }).then(function (data) {
      toast.success(data.draft && data.draft.was_edited ? 'Đã sửa và gửi cho khách.' : 'Đã gửi cho khách.');
      state.selectedId = null;
      return load({ autoSelect: false }).then(selectNext);
    }).catch(function (error) {
      toast.error(error.message || 'Gửi thất bại.');
      // Trạng thái nháp có thể đã đổi ở phiên khác; nạp lại cho khớp thực tế.
      load({ autoSelect: false });
    }).then(function () {
      state.busy = false;
      els.approve.disabled = false;
    });
  }

  function reject() {
    var draft = selected();
    if (!draft || state.busy) return;

    state.busy = true;
    request('/api_dashboard/drafts/' + draft.id + '/reject/', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ note: 'Bỏ qua tại trang duyệt tin' })
    }).then(function () {
      toast.info('Đã bỏ qua. Bạn tự trả lời khách ở trang hội thoại.');
      state.selectedId = null;
      return load({ autoSelect: false }).then(selectNext);
    }).catch(function (error) {
      toast.error(error.message || 'Không bỏ qua được.');
      load({ autoSelect: false });
    }).then(function () {
      state.busy = false;
    });
  }

  // ---------------------------------------------------------------- realtime

  function connectSocket() {
    if (!('WebSocket' in window)) return;
    try {
      var protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      var socket = new WebSocket(protocol + '//' + window.location.host + '/ws/dashboard/');
      socket.onmessage = function (event) {
        var payload;
        try { payload = JSON.parse(event.data); } catch (e) { return; }
        // Nháp mới hoặc nháp vừa xử lý ở phiên khác: đồng bộ lại hàng đợi,
        // giữ nguyên tin đang mở để không cướp mất thao tác đang gõ dở.
        if (payload && payload.type === 'draft_event') {
          load({ autoSelect: !state.selectedId });
        }
      };
      socket.onclose = function () { state.socket = null; };
      state.socket = socket;
    } catch (e) {
      state.socket = null;
    }
  }

  // ------------------------------------------------------------------ setup

  els.approve.addEventListener('click', approve);
  els.reject.addEventListener('click', reject);
  els.reset.addEventListener('click', function () {
    var draft = selected();
    if (!draft) return;
    els.text.value = draft.original_text || '';
    updateCounter();
    els.text.focus();
  });
  els.text.addEventListener('input', updateCounter);
  els.refresh.addEventListener('click', function () { load(); });
  els.statusFilter.addEventListener('change', function () {
    state.selectedId = null;
    load();
  });

  document.addEventListener('keydown', function (event) {
    var typing = document.activeElement === els.text;

    if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
      event.preventDefault();
      approve();
      return;
    }
    if (typing) return;

    if (event.key === 'j') { event.preventDefault(); move(1); }
    else if (event.key === 'k') { event.preventDefault(); move(-1); }
    else if (event.key === 'e' && selected()) { event.preventDefault(); els.text.focus(); }
  });

  load();
  connectSocket();
  // WebSocket có thể rớt sau proxy; poll thưa để hàng đợi không bao giờ đứng im.
  state.pollTimer = window.setInterval(function () {
    if (!state.busy && document.visibilityState === 'visible') {
      load({ autoSelect: !state.selectedId });
    }
  }, 20000);
})(window, document);
