'use strict';

/**
 * Trang "Nhắc lại khách" (/nhac-lai/).
 *
 * Tab theo trạng thái; tab "Chờ duyệt" là việc chính: đọc vì sao bot muốn nhắc, sửa câu nếu
 * cần, Gửi hoặc Bỏ qua (kèm lý do để chỉnh luật). Phím tắt giống trang Duyệt tin.
 */
(function (window, document) {
  var root = document.getElementById('followupPage');
  if (!root) return;

  var toast = window.Toast || { success: function () {}, error: function (m) { window.alert(m); }, info: function () {} };
  var canManage = root.dataset.canManage === '1';
  var GROUPS = JSON.parse(document.getElementById('fuGroups').textContent || '{}');
  var PAGES = JSON.parse(document.getElementById('fuPages').textContent || '[]');
  var STATUS_TITLES = {
    pending_review: 'Chờ duyệt', unanswered: 'Khách chờ trả lời', scheduled: 'Đã lên lịch', sent: 'Đã gửi',
    skipped: 'Không nhắc', problem: 'Lỗi / hết hạn', cancelled: 'Đã huỷ'
  };
  var SIGNAL_LABELS = {
    has_phone: 'Đã có SĐT', has_appointment: 'Có lịch hẹn', alarm: 'Dấu hiệu nặng',
    open_handoff: 'Đang chờ nhân viên', staff_involved: 'Nhân viên đã vào',
    last_is_ad_click: 'Vừa bấm câu quảng cáo', declined_contact: 'Từ chối cho số'
  };

  var $ = function (id) { return document.getElementById(id); };
  var els = {
    tabs: Array.prototype.slice.call(root.querySelectorAll('.fu-tab')),
    list: $('fuList'), listTitle: $('fuListTitle'), refresh: $('fuRefresh'), filters: $('fuGroupFilters'),
    empty: $('fuEmpty'), panel: $('fuPanel'), customer: $('fuCustomer'), lastAt: $('fuLastAt'),
    convLink: $('fuConvLink'), tags: $('fuTags'), deadline: $('fuDeadline'), reason: $('fuReason'),
    evidence: $('fuEvidence'), thread: $('fuThread'), compose: $('fuCompose'),
    text: $('fuText'), counter: $('fuCounter'), edited: $('fuEditedFlag'), reset: $('fuReset'),
    send: $('fuSend'), skipToggle: $('fuSkipToggle'), skipMenu: $('fuSkipMenu'),
    skipOptOut: $('fuSkipOptOut'), readonly: $('fuReadonly')
  };
  var state = { status: 'pending_review', items: [], selectedId: null, busy: false, groups: {}, threads: {} };
  Object.keys(GROUPS).forEach(function (g) { state.groups[g] = true; });

  // --------------------------------------------------------------- helpers

  function request(url, options) {
    var config = Object.assign({ credentials: 'same-origin', headers: {} }, options || {});
    if (String(config.method || 'GET').toUpperCase() !== 'GET') {
      var node = document.querySelector('[name=csrfmiddlewaretoken]');
      config.headers['X-CSRFToken'] = node ? node.value : '';
      config.headers['Content-Type'] = 'application/json';
    }
    return window.fetch(url, config).then(function (res) {
      return res.json().then(function (data) {
        if (!res.ok || data.ok === false) {
          var err = new Error((data && data.error) || 'Yêu cầu thất bại');
          err.data = data;
          throw err;
        }
        return data;
      });
    });
  }

  function post(url, body) {
    return request(url, { method: 'POST', body: JSON.stringify(body || {}) });
  }

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }

  function fmtTime(iso) {
    if (!iso) return '';
    var d = new Date(iso);
    return d.toLocaleString('vi-VN', { hour: '2-digit', minute: '2-digit', day: '2-digit', month: '2-digit' });
  }

  function remaining(seconds) {
    if (seconds <= 0) return 'đã quá hạn';
    var h = Math.floor(seconds / 3600);
    var m = Math.floor((seconds % 3600) / 60);
    return (h ? h + ' giờ ' : '') + m + ' phút';
  }

  function chip(group) {
    return el('span', 'fu-chip fu-chip--' + group, GROUPS[group] || group);
  }

  function selected() {
    for (var i = 0; i < state.items.length; i++) {
      if (state.items[i].id === state.selectedId) return state.items[i];
    }
    return null;
  }

  // --------------------------------------------------------------- list

  function renderFilters() {
    els.filters.innerHTML = '';
    var groupScoped = ['pending_review', 'sent', 'problem'].indexOf(state.status) >= 0;
    els.filters.hidden = !groupScoped;
    if (!groupScoped) return;
    Object.keys(GROUPS).forEach(function (g) {
      var b = el('button', 'fu-filter', GROUPS[g]);
      b.type = 'button';
      b.setAttribute('aria-pressed', state.groups[g] ? 'true' : 'false');
      b.addEventListener('click', function () {
        state.groups[g] = !state.groups[g];
        load();
      });
      els.filters.appendChild(b);
    });
  }

  function renderList() {
    els.list.innerHTML = '';
    if (!state.items.length) {
      els.list.appendChild(el('li', 'dr-list__loading', state.status === 'pending_review'
        ? 'Không có tin nào chờ duyệt.'
        : (state.status === 'unanswered' ? 'Không có khách nào đang chờ trả lời.' : 'Chưa có mục nào.')));
      return;
    }
    state.items.forEach(function (item) {
      var li = el('li', 'dr-item' + (item.id === state.selectedId ? ' is-active' : ''));
      li.tabIndex = 0;
      li.setAttribute('role', 'option');
      li.setAttribute('aria-selected', item.id === state.selectedId ? 'true' : 'false');
      var head = el('div', 'dr-item__head');
      head.appendChild(el('span', 'dr-item__name', item.customer_name));
      var dueText;
      var urgent = false;
      if (item.status === 'pending_review') {
        dueText = 'còn ' + remaining(item.seconds_to_deadline);
        urgent = item.seconds_to_deadline < 1800;
      } else if (item.status === 'unanswered') {
        dueText = 'chờ ' + remaining(item.seconds_waiting).replace(' phút', 'p');
        urgent = item.seconds_to_deadline < 3 * 3600;
      } else if (item.status === 'scheduled') {
        dueText = 'nhắc lúc ' + fmtTime(item.due_at);
      } else if (item.status === 'sent') {
        dueText = fmtTime(item.sent_at);
      } else {
        dueText = fmtTime(item.due_at);
      }
      head.appendChild(el('span', 'fu-item__due' + (urgent ? ' is-urgent' : ''), dueText));
      li.appendChild(head);
      li.appendChild(el('p', 'dr-item__ask', '“' + (item.last_customer_text || '…').slice(0, 90) + '”'));
      li.appendChild(el('p', 'dr-item__reply', item.reason_text || item.status_label));
      var chips = el('div', 'fu-item__chips');
      if (item.group) chips.appendChild(chip(item.group));
      if (item.ad_click) chips.appendChild(el('span', 'fu-chip fu-chip--ad', 'Từ quảng cáo'));
      if (item.customer_replied_at) chips.appendChild(el('span', 'fu-chip fu-chip--G2_ASKED', 'Khách đã trả lời'));
      if (chips.childNodes.length) li.appendChild(chips);
      li.addEventListener('click', function () { select(item.id); });
      li.addEventListener('keydown', function (e) { if (e.key === 'Enter') select(item.id); });
      els.list.appendChild(li);
    });
  }

  function updateStats(stats) {
    if (!stats) return;
    $('fuStatPending').textContent = stats.pending;
    $('fuStatScheduled').textContent = stats.scheduled;
    $('fuStatSent').textContent = stats.sent;
    $('fuStatRate').textContent = stats.reply_rate == null ? '—' : stats.reply_rate + '%';
    $('fuStatSkipped').textContent = stats.skipped;
    var badge = root.querySelector('[data-count="pending_review"]');
    if (badge) badge.textContent = stats.pending ? String(stats.pending) : '';
    var waiting = root.querySelector('[data-count="unanswered"]');
    if (waiting && stats.unanswered != null) waiting.textContent = stats.unanswered ? String(stats.unanswered) : '';
  }

  function load(keepSelection) {
    state.threads = {};
    var groups = Object.keys(state.groups).filter(function (g) { return state.groups[g]; });
    var url = '/api_dashboard/followups/?status=' + encodeURIComponent(state.status)
      + '&groups=' + encodeURIComponent(groups.join(','));
    els.list.innerHTML = '<li class="dr-list__loading">Đang tải…</li>';
    renderFilters();
    return request(url).then(function (data) {
      state.items = data.items || [];
      updateStats(data.stats);
      if (!keepSelection || !selected()) state.selectedId = state.items.length ? state.items[0].id : null;
      renderList();
      renderDetail();
    }).catch(function (err) {
      els.list.innerHTML = '';
      els.list.appendChild(el('li', 'dr-list__loading', err.message));
    });
  }

  // --------------------------------------------------------------- detail

  function select(id) {
    state.selectedId = id;
    closeSkipMenu();
    renderList();
    renderDetail();
  }

  function renderDeadline(item) {
    if (item.status === 'unanswered') {
      els.deadline.hidden = false;
      els.deadline.textContent = 'Khách đã chờ ' + remaining(item.seconds_waiting)
        + '. Phải trả lời trước ' + fmtTime(item.hard_deadline) + ' (còn ' + remaining(item.seconds_to_deadline)
        + ') — sau mốc này Facebook không cho trang nhắn nữa.';
      els.deadline.classList.toggle('is-urgent', item.seconds_to_deadline < 3 * 3600);
      return;
    }
    var pending = item.status === 'pending_review';
    els.deadline.hidden = !pending && item.status !== 'scheduled';
    if (pending) {
      els.deadline.textContent = 'Phải gửi trước ' + fmtTime(item.hard_deadline)
        + ' (còn ' + remaining(item.seconds_to_deadline) + ') — sau mốc này Facebook không cho gửi.';
      els.deadline.classList.toggle('is-urgent', item.seconds_to_deadline < 1800);
      els.send.disabled = item.seconds_to_deadline <= 0;
    } else if (item.status === 'scheduled') {
      els.deadline.textContent = 'Bot sẽ đọc lại hội thoại lúc ' + fmtTime(item.due_at) + ' rồi mới quyết định.';
      els.deadline.classList.remove('is-urgent');
    }
  }

  function renderDetail() {
    var item = selected();
    els.empty.hidden = !!item;
    els.panel.hidden = !item;
    if (!item) return;

    els.customer.textContent = item.customer_name;
    els.lastAt.textContent = 'Tin cuối của khách: ' + fmtTime(item.last_customer_message_at);
    els.convLink.href = item.conversation_url;
    els.tags.innerHTML = '';
    (item.group_tags && item.group_tags.length ? item.group_tags : (item.group ? [item.group] : []))
      .forEach(function (g) { els.tags.appendChild(chip(g)); });
    if (item.ad_click) els.tags.appendChild(el('span', 'fu-chip fu-chip--ad', 'Từ quảng cáo'));

    var pending = item.status === 'pending_review';
    renderDeadline(item);

    els.reason.textContent = item.reason_text || (item.status === 'scheduled' ? 'Đang đếm giờ' : item.status_label);
    els.evidence.innerHTML = '';
    (item.evidence || []).forEach(function (ev) {
      els.evidence.appendChild(el('li', null, '“' + ev.text + '”'));
    });

    renderThread(item);

    els.compose.hidden = !pending;
    els.readonly.hidden = pending || (!item.message_text && item.status !== 'unanswered');
    if (item.status === 'unanswered') {
      els.readonly.textContent = 'Không gửi tin nhắc tự động cho khách đang chờ được trả lời. '
        + 'Bấm "Mở hội thoại" để trả lời trực tiếp.';
      return;
    }
    if (pending) {
      els.text.value = item.message_text || '';
      onInput();
      els.send.disabled = item.seconds_to_deadline <= 0;
    } else if (item.message_text) {
      els.readonly.textContent = item.message_text;
      var meta = el('span', 'fu-readonly__meta',
        (item.sent_at ? 'Gửi lúc ' + fmtTime(item.sent_at) : item.status_label)
        + (item.decided_by ? ' · ' + item.decided_by : ' · tự động')
        + (item.was_edited ? ' · đã sửa' : '')
        + (item.customer_replied_at ? ' · khách trả lời ' + fmtTime(item.customer_replied_at) : '')
        + (item.skip_feedback ? ' · ' + item.skip_feedback : '')
        + (item.error ? ' · lỗi: ' + item.error : ''));
      els.readonly.appendChild(meta);
    }
  }

  // --------------------------------------------------------------- thread

  function dayKey(iso) {
    return iso ? new Date(iso).toLocaleDateString('vi-VN', { day: '2-digit', month: '2-digit' }) : '';
  }

  function bubble(kind, label, text, iso, tag) {
    var wrap = el('div', 'fu-msg fu-msg--' + kind);
    var meta = el('div', 'fu-msg__meta', label + (iso ? ' · ' + new Date(iso).toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' }) : ''));
    if (tag) meta.appendChild(el('span', 'fu-msg__tag', tag));
    wrap.appendChild(meta);
    wrap.appendChild(el('div', 'fu-msg__body', text));
    return wrap;
  }

  function drawThread(item, data) {
    if (state.selectedId !== item.id) return;
    var box = els.thread;
    box.innerHTML = '';
    if (data.more) {
      var more = el('div', 'fu-thread__more', '… ' + data.more + ' tin cũ hơn · ');
      var link = el('a', null, 'xem đầy đủ ↗');
      link.href = item.conversation_url;
      link.target = '_blank';
      link.rel = 'noopener';
      more.appendChild(link);
      box.appendChild(more);
    }
    var lastDay = '';
    (data.messages || []).forEach(function (m) {
      var day = dayKey(m.ts);
      if (day && day !== lastDay) { box.appendChild(el('div', 'fu-day', day)); lastDay = day; }
      box.appendChild(bubble(m.kind, m.label, m.text, m.ts, m.is_ack ? 'chào kết thúc' : ''));
    });
    if (item.status === 'pending_review') {
      box.appendChild(el('div', 'fu-day', 'Tin sẽ gửi nếu bạn duyệt'));
      var draft = bubble('draft', 'Tin nhắc (chưa gửi)', els.text.value || item.message_text || '', null, '');
      draft.id = 'fuDraftBubble';
      box.appendChild(draft);
    }
    box.scrollTop = box.scrollHeight;
  }

  function renderThread(item) {
    els.thread.innerHTML = '';
    els.thread.appendChild(el('div', 'fu-thread__more', 'Đang tải hội thoại…'));
    var cached = state.threads[item.session_id];
    if (cached) { drawThread(item, cached); return; }
    request('/api_dashboard/followups/thread/?session=' + encodeURIComponent(item.session_id))
      .then(function (data) { state.threads[item.session_id] = data; drawThread(item, data); })
      .catch(function (err) {
        if (state.selectedId !== item.id) return;
        els.thread.innerHTML = '';
        els.thread.appendChild(el('div', 'fu-thread__more', 'Không tải được hội thoại: ' + err.message));
      });
  }

  function onInput() {
    var item = selected();
    var len = els.text.value.length;
    els.counter.textContent = len + ' / 800';
    els.edited.hidden = !item || els.text.value.trim() === (item.original_text || '').trim();
    var draft = document.getElementById('fuDraftBubble');
    if (draft) draft.querySelector('.fu-msg__body').textContent = els.text.value;
  }

  // --------------------------------------------------------------- actions

  function afterAction(message) {
    toast.success(message);
    var index = state.items.findIndex(function (i) { return i.id === state.selectedId; });
    state.items.splice(index, 1);
    state.selectedId = state.items.length ? state.items[Math.min(index, state.items.length - 1)].id : null;
    renderList();
    renderDetail();
    load(true);
  }

  function send() {
    var item = selected();
    if (!item || state.busy || item.status !== 'pending_review') return;
    var text = els.text.value.trim();
    if (!text) { toast.error('Nội dung trống.'); return; }
    state.busy = true;
    els.send.disabled = true;
    post('/api_dashboard/followups/' + item.id + '/send/', { text: text })
      .then(function () { afterAction('Đã gửi tin nhắc cho ' + item.customer_name); })
      .catch(function (err) { toast.error(err.message); load(true); })
      .finally(function () { state.busy = false; els.send.disabled = false; });
  }

  function skip(feedback) {
    var item = selected();
    if (!item || state.busy) return;
    state.busy = true;
    post('/api_dashboard/followups/' + item.id + '/skip/', { feedback: feedback, opt_out: els.skipOptOut.checked })
      .then(function () { closeSkipMenu(); afterAction('Đã bỏ qua'); })
      .catch(function (err) { toast.error(err.message); })
      .finally(function () { state.busy = false; els.skipOptOut.checked = false; });
  }

  function closeSkipMenu() {
    els.skipMenu.hidden = true;
    els.skipToggle.setAttribute('aria-expanded', 'false');
  }

  els.skipToggle.addEventListener('click', function () {
    var open = els.skipMenu.hidden;
    els.skipMenu.hidden = !open;
    els.skipToggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (open) { var first = els.skipMenu.querySelector('button'); if (first) first.focus(); }
  });
  els.skipMenu.querySelectorAll('[data-feedback]').forEach(function (b) {
    b.addEventListener('click', function () { skip(b.dataset.feedback); });
  });
  document.addEventListener('click', function (e) {
    if (!els.skipMenu.hidden && !e.target.closest('.fu-skip')) closeSkipMenu();
  });

  els.send.addEventListener('click', send);
  els.text.addEventListener('input', onInput);
  els.reset.addEventListener('click', function () {
    var item = selected();
    if (item) { els.text.value = item.original_text || ''; onInput(); }
  });
  els.refresh.addEventListener('click', function () { load(true); });

  els.tabs.forEach(function (tab) {
    tab.addEventListener('click', function () {
      state.status = tab.dataset.status;
      els.tabs.forEach(function (t) {
        t.classList.toggle('is-active', t === tab);
        t.setAttribute('aria-selected', t === tab ? 'true' : 'false');
      });
      els.listTitle.textContent = STATUS_TITLES[state.status];
      state.selectedId = null;
      load();
    });
  });

  document.addEventListener('keydown', function (e) {
    if (document.querySelector('.cfg-modal:not([hidden])')) return;
    var typing = e.target === els.text || /INPUT|SELECT|TEXTAREA/.test(e.target.tagName);
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); send(); return; }
    if (typing) return;
    var index = state.items.findIndex(function (i) { return i.id === state.selectedId; });
    if (e.key === 'j' && index < state.items.length - 1) select(state.items[index + 1].id);
    else if (e.key === 'k' && index > 0) select(state.items[index - 1].id);
    else if (e.key === 'b' && selected() && selected().status === 'pending_review') els.skipToggle.click();
  });

  // --------------------------------------------------------------- modals

  function openModal(id) {
    var modal = $(id);
    modal.hidden = false;
    var focusable = modal.querySelector('input, select, textarea, button:not([data-close])');
    if (focusable) focusable.focus();
  }

  document.querySelectorAll('.cfg-modal').forEach(function (modal) {
    modal.addEventListener('click', function (e) {
      if (e.target === modal || e.target.hasAttribute('data-close')) modal.hidden = true;
    });
    modal.addEventListener('keydown', function (e) { if (e.key === 'Escape') modal.hidden = true; });
  });

  // ---- thử phân loại
  $('fuDryRunOpen').addEventListener('click', function () { openModal('fuDryRunModal'); });
  $('fuDryRunGo').addEventListener('click', function () {
    var box = $('fuDryRunResult');
    var value = $('fuDryRunInput').value.trim();
    if (!value) return;
    box.textContent = 'Bot đang đọc hội thoại…';
    post('/api_dashboard/followups/dry-run/', { session: value }).then(function (data) {
      var r = data.result;
      box.innerHTML = '';
      var send = r.decision === 'send';
      box.appendChild(el('div', 'fu-dry__verdict ' + (send ? 'is-send' : 'is-skip'),
        send ? 'Sẽ nhắc · ' + (data.group_label || r.group) : 'Không nhắc'));
      box.appendChild(el('div', null, r.reasonText || ''));
      if (send && data.due_at) box.appendChild(el('div', 'cfg-hint', 'Giờ gửi dự kiến: ' + fmtTime(data.due_at)));
      if (data.text) box.appendChild(el('div', 'fu-preview', data.text));
      if (r.veto && r.veto.veto) box.appendChild(el('div', 'cfg-hint', 'AI phủ quyết: ' + (r.veto.reason || '') + (r.veto.evidence ? ' — “' + r.veto.evidence + '”' : '')));
      var signals = el('div', 'fu-signals');
      Object.keys(SIGNAL_LABELS).forEach(function (k) {
        if (r.signals && k in r.signals) signals.appendChild(el('span', null, (r.signals[k] ? '✓ ' : '✗ ') + SIGNAL_LABELS[k]));
      });
      if (signals.childNodes.length) box.appendChild(signals);
    }).catch(function (err) { box.textContent = err.message; });
  });

  // ---- cài đặt
  if (canManage && $('fuSettingsOpen')) {
    var pageSelect = $('fuSetPage');
    PAGES.forEach(function (p, i) {
      var opt = el('option', null, p.page_name);
      opt.value = String(i);
      pageSelect.appendChild(opt);
    });

    var previewTimers = {};
    function previewGroup(group, textarea, out) {
      clearTimeout(previewTimers[group]);
      previewTimers[group] = setTimeout(function () {
        var templates = textarea.value.split('\n').map(function (s) { return s.trim(); }).filter(Boolean);
        post('/api_dashboard/followups/template-preview/', { group: group, templates: templates })
          .then(function (d) { out.textContent = d.text || 'Không mẫu nào dùng được — kiểm tra lại biến.'; })
          .catch(function () { out.textContent = ''; });
      }, 300);
    }

    function fillSettings() {
      var cfg = (PAGES[Number(pageSelect.value)] || {}).settings;
      if (!cfg) return;
      var mode = cfg.enabled ? cfg.mode : 'off';
      document.querySelectorAll('input[name=fuMode]').forEach(function (r) { r.checked = r.value === mode; });
      $('fuSetDelay').value = (cfg.delay_minutes / 60).toFixed(1).replace(/\.0$/, '');
      $('fuSetStart').value = cfg.window_start;
      $('fuSetEnd').value = cfg.window_end;
      $('fuSetStaffQuiet').value = cfg.staff_quiet_hours;
      var wrap = $('fuSetGroups');
      wrap.innerHTML = '';
      Object.keys(GROUPS).forEach(function (g) {
        var box = el('div', 'fu-group-set');
        var head = el('div', 'fu-group-set__head');
        head.appendChild(chip(g));
        var label = el('label', 'fu-radio');
        var check = document.createElement('input');
        check.type = 'checkbox';
        check.dataset.group = g;
        check.checked = !!cfg.groups[g];
        label.appendChild(check);
        label.appendChild(el('span', null, 'Bật nhóm này'));
        head.appendChild(label);
        box.appendChild(head);
        var ta = document.createElement('textarea');
        ta.rows = 3;
        ta.dataset.group = g;
        ta.setAttribute('aria-label', 'Mẫu câu nhóm ' + GROUPS[g]);
        ta.value = (cfg.templates[g] || []).join('\n');
        var out = el('div', 'fu-preview');
        ta.addEventListener('input', function () { previewGroup(g, ta, out); });
        box.appendChild(ta);
        box.appendChild(out);
        wrap.appendChild(box);
        previewGroup(g, ta, out);
      });
      $('fuSetError').hidden = true;
    }

    pageSelect.addEventListener('change', fillSettings);
    $('fuSettingsOpen').addEventListener('click', function () {
      if (!PAGES.length) { toast.error('Chưa có Facebook Page nào được kết nối.'); return; }
      fillSettings();
      openModal('fuSettingsModal');
    });

    $('fuSetSave').addEventListener('click', function () {
      var page = PAGES[Number(pageSelect.value)];
      var modeInput = document.querySelector('input[name=fuMode]:checked');
      var mode = modeInput ? modeInput.value : 'off';
      var prev = page.settings;
      if (mode === 'live' && !(prev.enabled && prev.mode === 'live')) {
        var ok = window.confirm('Chuyển sang TỰ GỬI: bot sẽ tự nhắn khách khi đến giờ, không qua duyệt.\n'
          + 'Nên chạy Xem trước vài ngày và xem tab "Không nhắc" trước. Tiếp tục?');
        if (!ok) return;
      }
      var delay = parseFloat($('fuSetDelay').value);
      var body = {
        enabled: mode !== 'off',
        mode: mode === 'off' ? prev.mode : mode,
        delay_minutes: Math.round((isNaN(delay) ? 23 : delay) * 60),
        window_start: $('fuSetStart').value || '08:30',
        window_end: $('fuSetEnd').value || '22:00',
        staff_quiet_hours: Math.max(0, parseInt($('fuSetStaffQuiet').value, 10) || 0),
        groups: {},
        templates: {}
      };
      document.querySelectorAll('#fuSetGroups input[type=checkbox]').forEach(function (c) { body.groups[c.dataset.group] = c.checked; });
      document.querySelectorAll('#fuSetGroups textarea').forEach(function (t) {
        body.templates[t.dataset.group] = t.value.split('\n').map(function (s) { return s.trim(); }).filter(Boolean);
      });
      post('/api_dashboard/followups/settings/' + encodeURIComponent(page.page_id) + '/', body)
        .then(function (d) {
          page.settings = d.settings;
          $('fuSettingsModal').hidden = true;
          toast.success('Đã lưu cài đặt nhắc lại cho ' + page.page_name);
        })
        .catch(function (err) { var box = $('fuSetError'); box.textContent = err.message; box.hidden = false; });
    });
  }

  load();
  // Đồng hồ "còn … phút" phải chạy kể cả khi không ai bấm gì.
  setInterval(function () {
    state.items.forEach(function (i) {
      i.seconds_to_deadline -= 60;
      if (i.seconds_waiting != null) i.seconds_waiting += 60;
    });
    if (['pending_review', 'scheduled', 'unanswered'].indexOf(state.status) >= 0) {
      renderList();
      var item = selected();
      if (item) renderDeadline(item);
    }
  }, 60000);
})(window, document);
