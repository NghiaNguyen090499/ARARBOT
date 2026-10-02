'use strict';

/**
 * Mobile City Chat Widget Embed Script
 * Tự động load widget vào trang web
 */

(function() {
  'use strict';
  
  // Cấu hình mặc định
  var defaultConfig = {
    // API Configuration
    flowiseUrl: 'https://chat.mobilecity.vn/api/v1/prediction/',
    flowId: '578b97cb-7363-4f31-bfc9-02747e8d0cb5',
    apiToken: 'REQUIRED_FLOWISE_TOKEN_AT_RUNTIME',
    dashboardUrl: 'https://your-domain.com/api',
    dashboardToken: 'REQUIRED_API_TOKEN_AT_RUNTIME',
    
    // Widget Configuration
    channel: 'web',
    title: 'Trợ lý ảo Mobile City',
    subtitle: 'Trực tuyến • Hãy để tôi được phục vụ bạn',
    welcomeMessage: 'Xin chào! Tôi là trợ lý ảo của Mobile City. Hãy để tôi được phục vụ bạn! Bạn cần hỗ trợ gì?',
    position: 'right', // 'right' or 'left'
    enableDashboardSync: true,
    
    // Optional: Custom toggle image URL
    toggleImage: null,
  };
  
  // Merge với config từ window.MOBILECITY_CONFIG nếu có
  var config = Object.assign({}, defaultConfig, window.MOBILECITY_CONFIG || {});
  
  // Load script chính
  function loadScript(src, callback) {
    var script = document.createElement('script');
    script.src = src;
    script.onload = callback;
    script.onerror = function() {
      console.error('Failed to load Mobile City Widget script');
    };
    document.head.appendChild(script);
  }
  
  // Khởi tạo widget
  function init() {
    var baseUrl = config.baseUrl || 'https://your-domain.com';
    var scriptUrl = baseUrl + '/static/js/chat-widget.js';
    
    loadScript(scriptUrl, function() {
      if (window.initMobileCityWidget) {
        window.initMobileCityWidget(config);
      } else {
        console.error('Mobile City Widget not found');
      }
    });
  }
  
  // Đợi DOM ready
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();


