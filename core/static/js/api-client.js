/* Shared production fetch/debug helpers. Page modules can adopt this
 * incrementally without changing their existing selectors or endpoints. */
(function (window, document) {
  'use strict';

  var debug = Boolean(window.APP_DEBUG) || new URLSearchParams(window.location.search).get('debug') === '1';
  var noop = function () {};
  var logger = debug && window.console ? window.console : { log: noop, info: noop, warn: noop, error: noop };

  function csrfToken() {
    var node = document.querySelector('[name=csrfmiddlewaretoken]');
    if (node && node.value) return node.value;
    var match = document.cookie.match(/(?:^|; )csrftoken=([^;]*)/);
    return match ? decodeURIComponent(match[1]) : '';
  }

  function request(url, options) {
    var config = Object.assign({ credentials: 'same-origin', headers: {} }, options || {});
    var method = String(config.method || 'GET').toUpperCase();
    if (method !== 'GET' && method !== 'HEAD') {
      config.headers['X-CSRFToken'] = config.headers['X-CSRFToken'] || csrfToken();
    }
    config.headers.Accept = config.headers.Accept || 'application/json';
    var controller = typeof AbortController === 'function' ? new AbortController() : null;
    var timeout = Number(config.timeout || 15000);
    delete config.timeout;
    if (controller) config.signal = config.signal || controller.signal;
    var timer = controller ? window.setTimeout(function () { controller.abort(); }, timeout) : null;
    return window.fetch(url, config).then(function (response) {
      if (timer) window.clearTimeout(timer);
      return response.text().then(function (body) {
        var data = null;
        try { data = body ? JSON.parse(body) : null; } catch (error) { data = body; }
        if (!response.ok) {
          var apiError = new Error((data && data.error) || response.statusText || 'Yêu cầu thất bại');
          apiError.status = response.status;
          apiError.data = data;
          throw apiError;
        }
        return data;
      });
    }).catch(function (error) {
      if (timer) window.clearTimeout(timer);
      logger.warn('[api]', method, url, error);
      throw error;
    });
  }

  window.ARAR = window.ARAR || {};
  window.ARAR.debug = logger;
  window.ARAR.api = request;
  window.ARAR.csrfToken = csrfToken;
})(window, document);
