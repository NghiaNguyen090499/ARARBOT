/*
 * Compatibility loader for legacy embed integrations.
 * Supports both window.MobileCityWidgetConfig and window.MOBILECITY_CONFIG.
 */
(function(window, document) {
  'use strict';
  'use strict';

  var loaderScript = document.currentScript;

  function inferBaseUrl() {
    var script = loaderScript;
    var src = script && script.src ? script.src : '';
    return src.replace(/\/static\/js\/[^/?#]+(?:[?#].*)?$/, '');
  }

  function normalizeConfig(raw) {
    raw = raw || {};
    var baseUrl = raw.baseUrl || raw.assetBaseUrl || inferBaseUrl();
    return {
      baseUrl: baseUrl,
      assetBaseUrl: raw.assetBaseUrl || baseUrl,
      flowiseUrl: raw.flowiseUrl || raw.flowiseApiBase,
      flowId: raw.flowId,
      apiToken: raw.apiToken,
      dashboardUrl: raw.dashboardUrl || raw.dashboardBase,
      dashboardToken: raw.dashboardToken,
      channel: raw.channel,
      title: raw.title,
      subtitle: raw.subtitle,
      welcomeMessage: raw.welcomeMessage,
      toggleImage: raw.toggleImage || raw.widgetImage,
      primaryColor: raw.primaryColor,
      position: raw.position,
      enableDashboardSync: raw.enableDashboardSync !== undefined ? raw.enableDashboardSync : raw.useDashboardSync
    };
  }

  function loadScript(src, done) {
    var existing = document.querySelector('script[data-mobilecity-core="1"]');
    if (existing) {
      existing.addEventListener('load', done, { once: true });
      if (window.initMobileCityWidget) done();
      return;
    }

    var script = document.createElement('script');
    script.src = src;
    script.async = true;
    script.dataset.mobilecityCore = '1';
    script.onload = done;
    script.onerror = function() {
      if (window.console && console.error) {
        console.error('Mobile City widget core failed to load');
      }
    };
    document.head.appendChild(script);
  }

  function init(config) {
    var normalized = normalizeConfig(config);
    var baseUrl = String(normalized.baseUrl || '').replace(/\/$/, '');
    var start = function() {
      if (window.initMobileCityWidget) {
        window.initMobileCityWidget(normalized);
      }
    };

    if (window.initMobileCityWidget) {
      start();
      return;
    }

    loadScript(baseUrl + '/static/js/chat-widget.js', start);
  }

  window.initMobileCityWidgetCompat = init;

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function() {
      init(window.MobileCityWidgetConfig || window.MOBILECITY_CONFIG || {});
    });
  } else {
    init(window.MobileCityWidgetConfig || window.MOBILECITY_CONFIG || {});
  }
})(window, document);
