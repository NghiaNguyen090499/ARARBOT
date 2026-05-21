/**
 * Mobile City Chat Widget - Embeddable Script
 * 
 * Usage:
 * <script src="https://chat.mobilecity.vn/static/js/mobilecity-widget-embed.js"></script>
 * 
 * Or with custom config:
 * <script>
 *   window.MobileCityWidgetConfig = {
 *     flowiseApiBase: 'https://chat.mobilecity.vn/api/v1/prediction/',
 *     flowId: '1daeea47-a7ae-42af-bef3-38deb5db3fed',
 *     apiToken: 'REQUIRED_FLOWISE_TOKEN_AT_RUNTIME',
 *     dashboardBase: 'https://chat.mobilecity.vn/api_dashboard',
 *     dashboardToken: 'REQUIRED_API_TOKEN_AT_RUNTIME',
 *     channel: 'web',
 *     widgetImage: 'https://chat.mobilecity.vn/static/core/mobile.jpg'
 *   };
 * </script>
 * <script src="https://chat.mobilecity.vn/static/js/mobilecity-widget-embed.js"></script>
 */

(function() {
  'use strict';

  // ===== CONFIGURATION =====
  const DEFAULT_CONFIG = {
    flowiseApiBase: 'https://chat.mobilecity.vn/api/v1/prediction/',
    flowId: '1daeea47-a7ae-42af-bef3-38deb5db3fed',
    apiToken: 'REQUIRED_FLOWISE_TOKEN_AT_RUNTIME',
    dashboardBase: 'https://chat.mobilecity.vn/api_dashboard',
    dashboardToken: 'REQUIRED_API_TOKEN_AT_RUNTIME',
    channel: 'web',
    widgetImage: 'https://chat.mobilecity.vn/static/svg/logochatbot-Kittl.svg',
    useDashboardSync: true,
    useDashboardWebSocket: false
  };

  // Merge with user config
  const CONFIG = Object.assign({}, DEFAULT_CONFIG, window.MobileCityWidgetConfig || {});

  // ===== WEBSOCKET CLIENT =====
  class WebSocketClient {
    constructor(sessionId, options = {}) {
      this.sessionId = sessionId;
      this.options = {
        reconnectInterval: 5000,
        maxReconnectAttempts: 10,
        pingInterval: 30000,
        ...options
      };
      
      this.ws = null;
      this.reconnectAttempts = 0;
      this.isConnected = false;
      this.isReconnecting = false;
      this.pingTimer = null;
      this.lastPing = null;
      
      this.onMessage = options.onMessage || (() => {});
      this.onConnectionChange = options.onConnectionChange || (() => {});
      this.onError = options.onError || (() => {});
      
      this.receivedMessageIds = new Set();
      this.lastMessageTimestamp = null;
    }
    
    connect() {
      if (this.ws && this.ws.readyState === WebSocket.OPEN) {
        return;
      }
      
      try {
        const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
        const wsUrl = `${protocol}//${window.location.host}/ws/conversation/${this.sessionId}/`;
        this.ws = new WebSocket(wsUrl);
        this.setupEventHandlers();
      } catch (error) {
        console.error('❌ WebSocket connection error:', error);
        this.onError(error);
        this.scheduleReconnect();
      }
    }
    
    setupEventHandlers() {
      this.ws.onopen = () => {
        this.isConnected = true;
        this.isReconnecting = false;
        this.reconnectAttempts = 0;
        this.onConnectionChange(true);
        this.startPingTimer();
        this.getRecentMessages();
      };
      
      this.ws.onmessage = (event) => {
        try {
          const data = JSON.parse(event.data);
          this.handleMessage(data);
        } catch (error) {
          console.error('❌ Error parsing WebSocket message:', error);
        }
      };
      
      this.ws.onclose = (event) => {
        this.isConnected = false;
        this.onConnectionChange(false);
        this.stopPingTimer();
        
        if (!this.isReconnecting && event.code !== 1000) {
          this.scheduleReconnect();
        }
      };
      
      this.ws.onerror = (error) => {
        console.error('❌ WebSocket error:', error);
        this.onError(error);
      };
    }
    
    handleMessage(data) {
      switch (data.type) {
        case 'connection':
          break;
        case 'pong':
          this.lastPing = new Date(data.timestamp);
          break;
        case 'message_update':
          this.handleNewMessage(data.message);
          break;
        case 'recent_messages':
          this.handleRecentMessages(data.messages);
          break;
        case 'error':
          console.error('❌ WebSocket server error:', data.error);
          this.onError(new Error(data.error));
          break;
      }
    }
    
    handleNewMessage(message) {
      if (this.receivedMessageIds.has(message.id)) {
        return;
      }
      this.receivedMessageIds.add(message.id);
      this.lastMessageTimestamp = message.ts;
      this.onMessage(message);
    }
    
    handleRecentMessages(messages) {
      messages.forEach(message => {
        if (!this.receivedMessageIds.has(message.id)) {
          this.receivedMessageIds.add(message.id);
          this.onMessage(message);
        }
      });
      if (messages.length > 0) {
        this.lastMessageTimestamp = messages[messages.length - 1].ts;
      }
    }
    
    send(data) {
      if (this.ws && this.ws.readyState === WebSocket.OPEN) {
        this.ws.send(JSON.stringify(data));
        return true;
      }
      return false;
    }
    
    ping() {
      this.send({
        type: 'ping',
        timestamp: new Date().toISOString()
      });
    }
    
    getRecentMessages(since = null) {
      this.send({
        type: 'get_recent_messages',
        since: since || this.lastMessageTimestamp
      });
    }
    
    startPingTimer() {
      this.stopPingTimer();
      this.pingTimer = setInterval(() => {
        this.ping();
        if (this.lastPing) {
          const timeSinceLastPong = Date.now() - this.lastPing.getTime();
          if (timeSinceLastPong > this.options.pingInterval * 2) {
            this.disconnect();
            this.scheduleReconnect();
          }
        }
      }, this.options.pingInterval);
    }
    
    stopPingTimer() {
      if (this.pingTimer) {
        clearInterval(this.pingTimer);
        this.pingTimer = null;
      }
    }
    
    scheduleReconnect() {
      if (this.isReconnecting || this.reconnectAttempts >= this.options.maxReconnectAttempts) {
        return;
      }
      
      this.isReconnecting = true;
      this.reconnectAttempts++;
      
      const delay = this.options.reconnectInterval * Math.pow(2, this.reconnectAttempts - 1);
      setTimeout(() => {
        this.connect();
      }, delay);
    }
    
    disconnect() {
      this.isReconnecting = true;
      this.stopPingTimer();
      
      if (this.ws) {
        this.ws.close(1000, 'Client disconnect');
        this.ws = null;
      }
      
      this.isConnected = false;
      this.onConnectionChange(false);
    }
  }

  // ===== WIDGET CLASS =====
  class MobileCityWidget {
    constructor(config) {
      this.config = config;
      this.isWidgetOpen = false;
      this.isTyping = false;
      this.currentChatId = null;
      this.apiCallInProgress = false;
      this.dashboardUserId = null;
      this.dashboardSessionId = null;
      this.sessionCleared = false;
      this.customerInfo = { name: '', phone: '', collected: false };
      this.messageDisplayCache = new Map();
      this.displayedMessageIds = new Set();
      this.lastMessageTimestamp = null;
      this.wsClient = null;
      this.lastAPICall = 0;
      
      this.init();
    }
    
    init() {
      this.injectStyles();
      this.injectHTML();
      this.attachEventListeners();
      this.ensureDashboardSession();
      
      if (this.config.useDashboardSync && this.config.useDashboardWebSocket) {
        this.startDashboardPolling();
      }
    }
    
    injectStyles() {
      if (document.getElementById('mobilecity-widget-styles')) {
        return; // Already injected
      }
      
      const style = document.createElement('style');
      style.id = 'mobilecity-widget-styles';
      style.textContent = this.getStyles();
      document.head.appendChild(style);
    }
    
    injectHTML() {
      if (document.getElementById('mobilecity-widget')) {
        return; // Already injected
      }
      
      const widget = document.createElement('div');
      widget.id = 'mobilecity-widget';
      widget.innerHTML = this.getHTML();
      document.body.appendChild(widget);
      
      // Store references
      this.widgetToggle = document.getElementById('mobilecity-widget-toggle');
      this.widgetContainer = document.getElementById('mobilecity-widget-container');
      this.widgetMessages = document.getElementById('mobilecity-widget-messages');
      this.widgetInput = document.getElementById('mobilecity-widget-input');
      this.widgetSend = document.getElementById('mobilecity-widget-send');
      this.notificationBubble = document.getElementById('mobilecity-notification-bubble');
      this.customerInfoContainer = document.getElementById('mobilecity-customer-info-container');
      this.widgetInputContainer = document.querySelector('.mobilecity-widget-input-container');
      this.connectionStatus = document.getElementById('mobilecity-connection-status');
    }
    
    attachEventListeners() {
      if (this.widgetToggle) {
        this.widgetToggle.addEventListener('click', (e) => this.toggleWidget(e));
      }
      
      if (this.widgetSend) {
        this.widgetSend.addEventListener('click', (e) => this.sendMessage(e));
      }
      
      if (this.widgetInput) {
        this.widgetInput.addEventListener('keydown', (e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            this.sendMessage(e);
          }
        });
      }
      
      // Quick actions
      const quickChips = document.querySelectorAll('.mobilecity-quick-chip');
      quickChips.forEach(chip => {
        chip.addEventListener('click', (e) => {
          const text = chip.textContent.trim();
          this.widgetInput.value = text;
          this.sendMessage();
        });
      });
      
      // Customer info form
      const customerForm = document.getElementById('mobilecity-customer-info-form');
      if (customerForm) {
        customerForm.addEventListener('submit', (e) => this.submitCustomerInfo(e));
      }
      
      const skipBtn = document.getElementById('mobilecity-skip-customer-info');
      if (skipBtn) {
        skipBtn.addEventListener('click', () => this.skipCustomerInfo());
      }
      
      // Clear session
      const clearBtn = document.getElementById('mobilecity-clear-session');
      if (clearBtn) {
        clearBtn.addEventListener('click', (e) => this.clearSession(e));
      }
    }
    
    // ===== STYLES =====
    getStyles() {
      return `
        :root {
          --mobilecity-bg: #f7f8fb;
          --mobilecity-card: #fff;
          --mobilecity-accent: #114473;
          --mobilecity-muted: #6b7280;
          --mobilecity-radius: 12px;
          --mobilecity-shadow: 0 8px 32px rgba(0,0,0,0.12);
        }
        
        #mobilecity-widget {
          position: fixed;
          bottom: 20px;
          right: 20px;
          z-index: 999999;
          font-family: Inter, Roboto, Arial, sans-serif;
        }
        
        .mobilecity-widget-toggle {
          width: 65px;
          height: 65px;
          border-radius: 50%;
          background: linear-gradient(135deg, #2d5e87 0%, #16625d 100%);
          border: none;
          cursor: pointer;
          box-shadow: 0 4px 12px rgba(17,68,115,0.3);
          display: flex;
          align-items: center;
          justify-content: center;
          color: white;
          font-size: 28px;
          transition: all 0.4s cubic-bezier(0.175, 0.885, 0.32, 1.275);
          position: relative;
          overflow: hidden;
        }
        
        .mobilecity-widget-toggle::before {
          content: '';
          position: absolute;
          top: 0;
          left: 0;
          right: 0;
          bottom: 0;
          background: linear-gradient(45deg, transparent, rgba(255,255,255,0.2), transparent);
          transform: translateX(-100%);
          transition: transform 0.6s ease;
        }
        
        .mobilecity-widget-toggle:hover::before {
          transform: translateX(100%);
        }
        
        .mobilecity-widget-toggle:hover {
          transform: scale(1.05);
          box-shadow: 0 6px 20px rgba(17,68,115,0.4);
        }
        
        .mobilecity-widget-toggle:active {
          transform: scale(0.95);
          transition: all 0.1s ease;
        }
        
        .mobilecity-widget-toggle img {
          width: 100%;
          height: 100%;
          border-radius: 50%;
          object-fit: cover;
          object-position: center;
          display: block;
          transition: all 0.3s ease;
          position: relative;
          z-index: 1;
        }
        
        .mobilecity-widget-toggle:hover img {
          transform: scale(1.1);
        }
        
        .mobilecity-widget-toggle img[src=""],
        .mobilecity-widget-toggle img:not([src]) {
          display: none;
        }
        
        /* Fallback icon when image fails to load */
        .mobilecity-fallback-icon {
          font-size: 28px;
          display: flex;
          align-items: center;
          justify-content: center;
          width: 100%;
          height: 100%;
          position: absolute;
          top: 0;
          left: 0;
          z-index: 1;
        }
        
        /* Pulse animation for notification */
        .mobilecity-widget-toggle.pulse {
          animation: mobilecity-pulse 2s infinite;
        }
        
        @keyframes mobilecity-pulse {
          0%, 100% {
            box-shadow: 0 4px 12px rgba(17,68,115,0.3);
          }
          50% {
            box-shadow: 0 4px 20px rgba(17,68,115,0.6);
          }
        }
        
        /* Loading state for image */
        .mobilecity-widget-toggle img[style*="opacity: 0"] {
          background: linear-gradient(135deg, #2d5e87 0%, #16625d 100%);
        }
        
        .mobilecity-notification-bubble {
          position: absolute;
          bottom: 70px;
          right: 0;
          background: #ff4757;
          color: white;
          padding: 8px 12px;
          border-radius: 20px;
          font-size: 12px;
          font-weight: 500;
          white-space: nowrap;
          box-shadow: 0 4px 12px rgba(255,71,87,0.3);
          animation: mobilecity-bounceIn 0.6s ease-out;
          z-index: 1000000;
          max-width: 200px;
        }
        
        .mobilecity-notification-bubble::after {
          content: '';
          position: absolute;
          top: 100%;
          right: 20px;
          border: 6px solid transparent;
          border-top-color: #ff4757;
        }
        
        @keyframes mobilecity-bounceIn {
          0% { opacity: 0; transform: scale(0.3) translateY(20px); }
          50% { opacity: 1; transform: scale(1.1) translateY(-5px); }
          100% { opacity: 1; transform: scale(1) translateY(0); }
        }
        
        .mobilecity-widget-container {
          position: absolute;
          bottom: 80px;
          right: 0;
          width: 380px;
          height: 500px;
          background: var(--mobilecity-card);
          border-radius: var(--mobilecity-radius);
          box-shadow: var(--mobilecity-shadow);
          display: none;
          flex-direction: column;
          overflow: hidden;
          border: 1px solid rgba(15,23,42,0.08);
        }
        
        .mobilecity-widget-container.show {
          display: flex;
          animation: mobilecity-slideUp 0.3s ease;
        }
        
        @keyframes mobilecity-slideUp {
          from { opacity: 0; transform: translateY(20px); }
          to { opacity: 1; transform: translateY(0); }
        }
        
        .mobilecity-widget-header {
          background: var(--mobilecity-accent);
          color: white;
          padding: 16px;
          display: flex;
          justify-content: space-between;
          align-items: center;
        }
        
        .mobilecity-widget-title {
          font-weight: 600;
          font-size: 16px;
        }
        
        .mobilecity-widget-subtitle {
          font-size: 12px;
          opacity: 0.8;
        }
        
        .mobilecity-connection-status {
          width: 8px;
          height: 8px;
          border-radius: 50%;
          margin-left: 8px;
          display: inline-block;
        }
        
        .mobilecity-connection-status.online {
          background: #10b981;
          box-shadow: 0 0 6px rgba(16, 185, 129, 0.5);
        }
        
        .mobilecity-connection-status.offline {
          background: #ef4444;
          box-shadow: 0 0 6px rgba(239, 68, 68, 0.5);
        }
        
        .mobilecity-widget-header-actions {
          display: flex;
          align-items: center;
          gap: 8px;
        }
        
        .mobilecity-widget-close,
        .mobilecity-widget-clear {
          background: none;
          border: none;
          color: white;
          cursor: pointer;
          font-size: 18px;
          padding: 4px;
          border-radius: 4px;
          transition: all 0.2s ease;
        }
        
        .mobilecity-widget-close:hover,
        .mobilecity-widget-clear:hover {
          background: rgba(255,255,255,0.1);
        }
        
        .mobilecity-widget-messages {
          flex: 1;
          padding: 16px;
          overflow-y: auto;
          background: #fafbfc;
        }
        
        .mobilecity-message {
          margin-bottom: 12px;
          display: flex;
          opacity: 0;
          transform: translateY(20px);
          animation: mobilecity-messageSlideIn 0.5s ease-out forwards;
        }
        
        @keyframes mobilecity-messageSlideIn {
          to { opacity: 1; transform: translateY(0); }
        }
        
        .mobilecity-message.user {
          justify-content: flex-end;
        }
        
        .mobilecity-message.bot {
          justify-content: flex-start;
        }
        
        .mobilecity-message-bubble {
          max-width: 80%;
          padding: 10px 14px;
          border-radius: 18px;
          line-height: 1.4;
          font-size: 14px;
        }
        
        .mobilecity-message-bubble.user {
          background: linear-gradient(135deg, #10b981, #059669);
          color: white;
          border-bottom-right-radius: 4px;
        }
        
        .mobilecity-message-bubble.bot {
          background: #ffffff;
          color: #1f2937;
          border: 1px solid #e5e7eb;
          border-bottom-left-radius: 4px;
        }
        
        .mobilecity-widget-input-container {
          padding: 16px;
          background: white;
          border-top: 1px solid #e5e7eb;
        }
        
        .mobilecity-widget-quick-actions {
          display: flex;
          gap: 8px;
          margin-bottom: 12px;
          flex-wrap: wrap;
        }
        
        .mobilecity-quick-chip {
          background: linear-gradient(135deg, #f3f4f6, #ffffff);
          color: #374151;
          padding: 8px 16px;
          border-radius: 20px;
          font-size: 12px;
          font-weight: 500;
          cursor: pointer;
          border: 2px solid #e5e7eb;
          transition: all 0.3s ease;
        }
        
        .mobilecity-quick-chip:hover {
          background: linear-gradient(135deg, #114473, #1c5a5e);
          color: white;
          transform: translateY(-2px);
          box-shadow: 0 4px 12px rgba(17,68,115,0.3);
        }
        
        .mobilecity-widget-input-row {
          display: flex;
          gap: 8px;
          align-items: center;
        }
        
        .mobilecity-widget-input {
          flex: 1;
          padding: 12px 18px;
          border: 2px solid #d1d5db;
          border-radius: 25px;
          font-size: 14px;
          outline: none;
          transition: all 0.3s ease;
        }
        
        .mobilecity-widget-input:focus {
          border-color: var(--mobilecity-accent);
          box-shadow: 0 0 0 3px rgba(17,68,115,0.1);
        }
        
        .mobilecity-widget-send {
          background: linear-gradient(135deg, var(--mobilecity-accent), #1c5a5e);
          color: white;
          border: none;
          padding: 12px 20px;
          border-radius: 25px;
          cursor: pointer;
          font-size: 14px;
          font-weight: 600;
          transition: all 0.3s ease;
        }
        
        .mobilecity-widget-send:hover {
          transform: translateY(-2px);
          box-shadow: 0 4px 12px rgba(17,68,115,0.3);
        }
        
        .mobilecity-widget-send:disabled {
          background: #9ca3af;
          cursor: not-allowed;
        }
        
        .mobilecity-typing-indicator {
          display: flex;
          align-items: center;
          gap: 8px;
          padding: 12px 18px;
          background: linear-gradient(135deg, #f8fafc, #ffffff);
          border: 2px solid #e5e7eb;
          border-radius: 20px;
          border-bottom-left-radius: 6px;
          font-size: 14px;
          color: #6b7280;
        }
        
        .mobilecity-typing-dots {
          display: flex;
          gap: 2px;
        }
        
        .mobilecity-typing-dot {
          width: 8px;
          height: 8px;
          background: linear-gradient(135deg, #114473, #1c5a5e);
          border-radius: 50%;
          animation: mobilecity-typingPulse 1.4s infinite ease-in-out;
        }
        
        .mobilecity-typing-dot:nth-child(1) { animation-delay: -0.32s; }
        .mobilecity-typing-dot:nth-child(2) { animation-delay: -0.16s; }
        .mobilecity-typing-dot:nth-child(3) { animation-delay: 0s; }
        
        @keyframes mobilecity-typingPulse {
          0%, 80%, 100% { transform: scale(0.8); opacity: 0.5; }
          40% { transform: scale(1); opacity: 1; }
        }
        
        .mobilecity-customer-info-container {
          padding: 20px;
          background: linear-gradient(135deg, #f8fafc 0%, #f1f5f9 100%);
          border-radius: 16px;
          margin: 16px;
        }
        
        .mobilecity-form-group {
          margin-bottom: 16px;
        }
        
        .mobilecity-form-label {
          display: block;
          font-size: 13px;
          font-weight: 600;
          color: #374151;
          margin-bottom: 6px;
        }
        
        .mobilecity-form-label .required {
          color: #ef4444;
        }
        
        .mobilecity-form-input {
          width: 100%;
          padding: 10px 14px;
          border: 2px solid #e5e7eb;
          border-radius: 10px;
          font-size: 14px;
          transition: all 0.3s ease;
          outline: none;
          box-sizing: border-box;
        }
        
        .mobilecity-form-input:focus {
          border-color: var(--mobilecity-accent);
          box-shadow: 0 0 0 3px rgba(17, 68, 115, 0.1);
        }
        
        .mobilecity-form-actions {
          display: flex;
          gap: 10px;
          margin-top: 20px;
        }
        
        .mobilecity-btn-submit,
        .mobilecity-btn-skip {
          flex: 1;
          padding: 12px 20px;
          border: none;
          border-radius: 10px;
          font-size: 14px;
          font-weight: 600;
          cursor: pointer;
          transition: all 0.3s ease;
        }
        
        .mobilecity-btn-submit {
          background: linear-gradient(135deg, var(--mobilecity-accent), #1c5a5e);
          color: white;
        }
        
        .mobilecity-btn-skip {
          background: #f3f4f6;
          color: #6b7280;
        }
        
        @media (max-width: 480px) {
          .mobilecity-widget-container {
            width: calc(100vw - 20px);
            height: 400px;
            max-height: calc(100vh - 120px);
            position: fixed;
            top: 50%;
            left: 50%;
            right: auto;
            bottom: auto;
            transform: translate(-50%, -50%);
          }
        }
      `;
    }
    
    // ===== HTML TEMPLATE =====
    getHTML() {
      return `
        <button type="button" class="mobilecity-widget-toggle" id="mobilecity-widget-toggle">
          <img src="${this.config.widgetImage}" alt="Chat" 
               onerror="this.onerror=null; this.style.display='none'; if(!this.parentElement.querySelector('.mobilecity-fallback-icon')) { const icon = document.createElement('span'); icon.className='mobilecity-fallback-icon'; icon.textContent='💬'; icon.style.cssText='font-size: 28px; display: flex; align-items: center; justify-content: center; width: 100%; height: 100%;'; this.parentElement.appendChild(icon); }"
               onload="this.style.opacity='1';"
               style="opacity: 0; transition: opacity 0.3s ease;">
        </button>
        <div class="mobilecity-notification-bubble" id="mobilecity-notification-bubble" style="display: none;">
          Nhấn vào đây để mình tư vấn!
        </div>
        
        <div class="mobilecity-widget-container" id="mobilecity-widget-container">
          <div class="mobilecity-widget-header">
            <div>
              <div class="mobilecity-widget-title">
                Trợ lý ảo Mobile City
                <span class="mobilecity-connection-status" id="mobilecity-connection-status"></span>
              </div>
              <div class="mobilecity-widget-subtitle" id="mobilecity-widget-subtitle">
                Trực tuyến • Hãy để tôi được phục vụ bạn
              </div>
            </div>
            <div class="mobilecity-widget-header-actions">
              <button type="button" class="mobilecity-widget-clear" id="mobilecity-clear-session" title="Xóa session">🗑️</button>
              <button type="button" class="mobilecity-widget-close" onclick="window.mobilecityWidget?.toggleWidget(event)">×</button>
            </div>
          </div>
          
          <div class="mobilecity-widget-messages" id="mobilecity-widget-messages">
            <div class="mobilecity-customer-info-container" id="mobilecity-customer-info-container" style="display: none;">
              <div style="text-align: center; margin-bottom: 20px;">
                <div style="font-size: 40px; margin-bottom: 8px;">👋</div>
                <h2 style="font-size: 18px; font-weight: 700; color: #1e293b; margin: 0 0 6px 0;">Xin chào!</h2>
                <p style="font-size: 13px; color: #64748b; margin: 0;">Vui lòng cho chúng tôi biết thông tin của bạn để được hỗ trợ tốt hơn</p>
              </div>
              
              <form id="mobilecity-customer-info-form">
                <div class="mobilecity-form-group">
                  <label class="mobilecity-form-label">
                    Họ và tên<span class="required">*</span>
                  </label>
                  <input type="text" class="mobilecity-form-input" id="mobilecity-customer-name" placeholder="Nhập họ và tên..." required autocomplete="name">
                </div>
                
                <div class="mobilecity-form-group">
                  <label class="mobilecity-form-label">
                    Số điện thoại<span class="required">*</span>
                  </label>
                  <input type="tel" class="mobilecity-form-input" id="mobilecity-customer-phone" placeholder="Nhập số điện thoại..." required pattern="[0-9]{10,11}" autocomplete="tel">
                </div>
                
                <div class="mobilecity-form-actions">
                  <button type="button" class="mobilecity-btn-skip" id="mobilecity-skip-customer-info">Bỏ qua</button>
                  <button type="submit" class="mobilecity-btn-submit">Bắt đầu chat</button>
                </div>
              </form>
            </div>
          </div>
          
          <div class="mobilecity-widget-input-container">
            <div class="mobilecity-widget-quick-actions">
              <div class="mobilecity-quick-chip">Xem sản phẩm</div>
              <div class="mobilecity-quick-chip">Tra đơn</div>
              <div class="mobilecity-quick-chip">Khuyến mãi</div>
              <div class="mobilecity-quick-chip">Liên hệ</div>
            </div>
            
            <div class="mobilecity-widget-input-row">
              <input type="text" class="mobilecity-widget-input" id="mobilecity-widget-input" placeholder="Nhập tin nhắn...">
              <button type="button" class="mobilecity-widget-send" id="mobilecity-widget-send">Gửi</button>
            </div>
          </div>
        </div>
      `;
    }
    
    // ===== UTILITY FUNCTIONS =====
    randomString(len = 12) {
      const chars = 'abcdefghijklmnopqrstuvwxyz0123456789';
      let s = '';
      for (let i = 0; i < len; i++) {
        s += chars[Math.floor(Math.random() * chars.length)];
      }
      return s;
    }
    
    getApiBaseUrl() {
      const hostname = window.location.hostname;
      const protocol = window.location.protocol;
      const port = window.location.port;
      
      if (hostname === 'localhost' || hostname === '127.0.0.1') {
        return `${protocol}//${hostname}:${port || 8002}/api_dashboard`;
      }
      
      return `${protocol}//${hostname}${port ? ':' + port : ''}/api_dashboard`;
    }
    
    ensureDashboardSession() {
      if (this.sessionCleared && this.dashboardUserId && this.dashboardSessionId) {
        return;
      }
      
      try {
        this.dashboardUserId = localStorage.getItem('mobilecity_dashboard_user_id');
        if (!this.dashboardUserId) {
          this.dashboardUserId = 'user_' + this.randomString(16);
          localStorage.setItem('mobilecity_dashboard_user_id', this.dashboardUserId);
        }
        this.dashboardSessionId = `${this.config.channel}:${this.dashboardUserId}`;
      } catch (e) {
        this.dashboardUserId = this.dashboardUserId || ('user_' + this.randomString(16));
        this.dashboardSessionId = `${this.config.channel}:${this.dashboardUserId}`;
      }
    }
    
    // ===== MESSAGE HANDLING =====
    addMessage(text, sender = 'bot') {
      const normalizedText = text.replace(/\s+/g, ' ').trim();
      const messageKey = `${sender}_${normalizedText}`;
      const now = Date.now();
      
      if (this.messageDisplayCache.has(messageKey)) {
        const lastDisplayTime = this.messageDisplayCache.get(messageKey);
        if (now - lastDisplayTime < 10000) {
          return; // Duplicate blocked
        }
      }
      
      this.messageDisplayCache.set(messageKey, now);
      
      const messageDiv = document.createElement('div');
      messageDiv.className = `mobilecity-message ${sender}`;
      
      const bubbleDiv = document.createElement('div');
      bubbleDiv.className = `mobilecity-message-bubble ${sender}`;
      
      if (sender === 'bot') {
        bubbleDiv.innerHTML = this.formatBotMessage(text);
      } else {
        bubbleDiv.textContent = text.trim();
      }
      
      messageDiv.appendChild(bubbleDiv);
      this.widgetMessages.appendChild(messageDiv);
      
      setTimeout(() => {
        this.widgetMessages.scrollTo({
          top: this.widgetMessages.scrollHeight,
          behavior: 'smooth'
        });
      }, 100);
    }
    
    formatBotMessage(text) {
      if (!text) return '';
      
      // Simple formatting - preserve line breaks
      return text
        .replace(/\n/g, '<br>')
        .replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>')
        .replace(/\*(.*?)\*/g, '<em>$1</em>');
    }
    
    showTypingIndicator() {
      if (this.isTyping) return;
      
      this.isTyping = true;
      const messageDiv = document.createElement('div');
      messageDiv.className = 'mobilecity-message bot';
      messageDiv.id = 'mobilecity-typing-indicator';
      
      const bubbleDiv = document.createElement('div');
      bubbleDiv.className = 'mobilecity-typing-indicator';
      bubbleDiv.innerHTML = `
        Tôi đang tìm kiếm giúp bạn...
        <div class="mobilecity-typing-dots">
          <div class="mobilecity-typing-dot"></div>
          <div class="mobilecity-typing-dot"></div>
          <div class="mobilecity-typing-dot"></div>
        </div>
      `;
      
      messageDiv.appendChild(bubbleDiv);
      this.widgetMessages.appendChild(messageDiv);
      this.widgetMessages.scrollTop = this.widgetMessages.scrollHeight;
    }
    
    hideTypingIndicator() {
      const indicator = document.getElementById('mobilecity-typing-indicator');
      if (indicator) {
        indicator.remove();
      }
      this.isTyping = false;
    }
    
    // ===== API CALLS =====
    async callFlowiseAPI(question, attempt = 1) {
      const url = `${this.config.flowiseApiBase}${this.config.flowId}`;
      
      const requestBody = {
        question: question,
        overrideConfig: {
          sessionId: this.currentChatId || this.generateSessionId()
        }
      };
      
      try {
        const controller = new AbortController();
        const timeoutId = setTimeout(() => controller.abort(), 30000);
        
        const response = await fetch(url, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'Authorization': `Bearer ${this.config.apiToken}`
          },
          body: JSON.stringify(requestBody),
          signal: controller.signal
        });
        
        clearTimeout(timeoutId);
        
        if (!response.ok) {
          throw new Error(`HTTP ${response.status}`);
        }
        
        const data = await response.json();
        
        if (data.sessionId) {
          this.currentChatId = data.sessionId;
        }
        
        return this.processFlowiseResponse(data);
      } catch (error) {
        if (attempt < 3 && error.name !== 'AbortError') {
          await new Promise(resolve => setTimeout(resolve, 1000 * attempt));
          return this.callFlowiseAPI(question, attempt + 1);
        }
        throw error;
      }
    }
    
    processFlowiseResponse(data) {
      let responseText = '';
      
      if (data.text) {
        responseText = data.text;
      } else if (data.data && data.data.text) {
        responseText = data.data.text;
      } else if (data.output && data.output.text) {
        responseText = data.output.text;
      } else if (data.message) {
        responseText = data.message;
      } else if (data.answer) {
        responseText = data.answer;
      } else if (typeof data === 'string') {
        responseText = data;
      }
      
      if (responseText) {
        responseText = responseText
          .replace(/\\n/g, '\n')
          .replace(/\r\n/g, '\n')
          .replace(/\r/g, '\n')
          .trim();
      }
      
      if (!responseText) {
        responseText = 'Xin lỗi, tôi không thể xử lý phản hồi từ hệ thống.';
      }
      
      return { text: responseText };
    }
    
    generateSessionId() {
      return 'chat_' + Date.now() + '_' + Math.random().toString(36).substr(2, 9);
    }
    
    async dashboardSendInbound(text) {
      if (!this.config.useDashboardSync) return null;
      
      try {
        const url = `${this.config.dashboardBase}/inbound/`;
        const body = {
          channel: this.config.channel,
          user_id: this.dashboardUserId,
          session_id: this.dashboardSessionId,
          message: {
            type: 'text',
            text: text,
            attachments: []
          },
          timestamp: Date.now(),
          raw: {
            source: 'chat-widget',
            user_agent: navigator.userAgent,
            page_url: window.location.href,
            customer_name: this.customerInfo.name || null,
            customer_phone: this.customerInfo.phone || null
          }
        };
        
        const res = await fetch(url, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'Authorization': `Bearer ${this.config.dashboardToken}`
          },
          body: JSON.stringify(body)
        });
        
        if (!res.ok) return null;
        return await res.json();
      } catch (error) {
        console.error('Dashboard inbound error:', error);
        return null;
      }
    }
    
    async dashboardSendOutbound(text) {
      if (!this.config.useDashboardSync) return null;
      
      try {
        const url = `${this.config.dashboardBase}/inbound/`;
        const body = {
          channel: this.config.channel,
          user_id: 'bot',
          session_id: this.dashboardSessionId,
          message: {
            type: 'text',
            text: text,
            attachments: []
          },
          timestamp: Date.now(),
          raw: {
            source: 'flowise-bot',
            flow_id: this.config.flowId
          }
        };
        
        const res = await fetch(url, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'Authorization': `Bearer ${this.config.dashboardToken}`
          },
          body: JSON.stringify(body)
        });
        
        if (!res.ok) return null;
        return await res.json();
      } catch (error) {
        console.error('Dashboard outbound error:', error);
        return null;
      }
    }
    
    async dashboardGetConversation() {
      if (!this.config.useDashboardSync) return null;
      
      try {
        const url = `${this.config.dashboardBase}/conversation/?session_id=${encodeURIComponent(this.dashboardSessionId)}`;
        const res = await fetch(url, {
          method: 'GET',
          headers: {
            'Authorization': `Bearer ${this.config.dashboardToken}`
          }
        });
        
        if (!res.ok) return null;
        return await res.json();
      } catch (err) {
        console.error('Error getting conversation:', err);
        return null;
      }
    }
    
    canMakeAPICall() {
      const now = Date.now();
      if (now - this.lastAPICall < 1000) {
        return false;
      }
      this.lastAPICall = now;
      return true;
    }
    
    // ===== WEBSOCKET =====
    startDashboardPolling() {
      if (this.wsClient && this.wsClient.isConnected) {
        return;
      }
      
      if (this.wsClient) {
        this.wsClient.disconnect();
        this.wsClient = null;
      }
      
      setTimeout(() => {
        this.wsClient = new WebSocketClient(this.dashboardSessionId, {
          onMessage: (message) => {
            const messageId = message.id;
            
            if (this.displayedMessageIds.has(messageId)) {
              return;
            }
            
            this.displayedMessageIds.add(messageId);
            this.lastMessageTimestamp = message.ts;
            
            if (message.direction === 'out' && message.text) {
              const isFromAgent = message.raw && message.raw.source === 'agent';
              if (isFromAgent) {
                this.addMessage(`👨‍💼 Nhân viên: ${message.text}`, 'bot');
              } else {
                this.addMessage(message.text, 'bot');
              }
            }
          },
          onConnectionChange: (connected) => {
            if (connected && this.connectionStatus) {
              this.connectionStatus.className = 'mobilecity-connection-status online';
            } else if (this.connectionStatus) {
              this.connectionStatus.className = 'mobilecity-connection-status offline';
            }
          },
          onError: (error) => {
            console.error('WebSocket error:', error);
          }
        });
        
        this.wsClient.connect();
      }, 100);
    }
    
    stopDashboardPolling() {
      if (this.wsClient) {
        this.wsClient.disconnect();
        this.wsClient = null;
      }
    }
    
    // ===== UI ACTIONS =====
    toggleWidget(event) {
      if (event) {
        event.preventDefault();
        event.stopPropagation();
      }
      
      this.isWidgetOpen = !this.isWidgetOpen;
      
      if (this.isWidgetOpen) {
        this.hideNotificationBubble();
        this.widgetContainer.classList.add('show');
        
        const messageCount = this.widgetMessages.querySelectorAll('.mobilecity-message').length;
        
        if (messageCount === 0) {
          if (!this.customerInfo.collected) {
            this.showCustomerInfoForm();
          } else {
            const greeting = this.customerInfo.name
              ? `Xin chào ${this.customerInfo.name}! Tôi là trợ lý ảo của Mobile City. Hãy để tôi được phục vụ bạn!`
              : 'Xin chào! Tôi là trợ lý ảo của Mobile City. Hãy để tôi được phục vụ bạn!';
            this.addMessage(greeting, 'bot');
            this.widgetInput.focus();
          }
          this.currentChatId = null;
        } else {
          this.widgetInput.focus();
        }
        
        if (this.config.useDashboardSync) {
          this.resetDashboardTracking();
          if (this.config.useDashboardWebSocket) {
            this.startDashboardPolling();
          }
        }
      } else {
        this.widgetContainer.classList.remove('show');
        this.stopDashboardPolling();
        
        setTimeout(() => {
          this.showNotificationBubble();
        }, 1000);
      }
    }
    
    async sendMessage(event) {
      if (event) {
        event.preventDefault();
        event.stopPropagation();
      }
      
      const text = this.widgetInput.value.trim();
      if (!text || this.isTyping || this.apiCallInProgress) return false;
      
      this.apiCallInProgress = true;
      this.addMessage(text, 'user');
      this.widgetInput.value = '';
      this.widgetSend.disabled = true;
      this.showTypingIndicator();
      
      try {
        if (this.config.useDashboardSync && this.canMakeAPICall()) {
          try {
            await this.dashboardSendInbound(text);
          } catch (e) {
            console.warn('Dashboard sync failed:', e);
          }
        }
        
        let conversationMode = 'bot';
        if (this.config.useDashboardSync && this.dashboardSessionId) {
          try {
            const convInfo = await this.dashboardGetConversation();
            if (convInfo && convInfo.ok && convInfo.conversation) {
              conversationMode = convInfo.conversation.mode;
            }
          } catch (e) {
            console.error('Failed to get conversation mode:', e);
          }
        }
        
        if (conversationMode === 'bot') {
          const response = await this.callFlowiseAPI(text);
          this.hideTypingIndicator();
          
          const formattedResponse = response.text;
          await new Promise(resolve => setTimeout(resolve, 300));
          this.addMessage(formattedResponse, 'bot');
          
          if (this.config.useDashboardSync && formattedResponse) {
            try {
              await this.dashboardSendOutbound(formattedResponse);
            } catch (e) {
              console.error('Dashboard bot sync failed:', e);
            }
          }
        } else {
          this.hideTypingIndicator();
          this.addMessage('💬 Nhân viên đang xem tin nhắn của bạn và sẽ phản hồi ngay...', 'bot');
          
          if (!this.wsClient || !this.wsClient.isConnected) {
            this.startDashboardPolling();
          }
        }
      } catch (error) {
        console.error('Send message error:', error);
        this.hideTypingIndicator();
        this.addMessage('Xin lỗi, có lỗi xảy ra khi kết nối với hệ thống. Vui lòng thử lại.', 'bot');
      } finally {
        this.apiCallInProgress = false;
        this.widgetSend.disabled = false;
        this.widgetInput.focus();
      }
      
      return false;
    }
    
    showCustomerInfoForm() {
      if (this.customerInfoContainer) {
        this.customerInfoContainer.style.display = 'block';
      }
      if (this.widgetInputContainer) {
        this.widgetInputContainer.style.display = 'none';
      }
      setTimeout(() => {
        if (this.customerInfoContainer) {
          this.customerInfoContainer.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
        const nameInput = document.getElementById('mobilecity-customer-name');
        if (nameInput) nameInput.focus();
      }, 100);
    }
    
    hideCustomerInfoForm() {
      if (this.customerInfoContainer) {
        this.customerInfoContainer.style.display = 'none';
      }
      if (this.widgetInputContainer) {
        this.widgetInputContainer.style.display = 'block';
      }
    }
    
    submitCustomerInfo(event) {
      event.preventDefault();
      
      const name = document.getElementById('mobilecity-customer-name')?.value.trim();
      const phone = document.getElementById('mobilecity-customer-phone')?.value.trim();
      
      if (!name || !phone) {
        alert('Vui lòng nhập đầy đủ thông tin!');
        return;
      }
      
      if (!/^[0-9]{10,11}$/.test(phone)) {
        alert('Số điện thoại không hợp lệ! Vui lòng nhập 10-11 chữ số.');
        return;
      }
      
      this.customerInfo.name = name;
      this.customerInfo.phone = phone;
      this.customerInfo.collected = true;
      
      this.updateWidgetSubtitle();
      this.hideCustomerInfoForm();
      
      const greeting = `Xin chào ${this.customerInfo.name}! Tôi là trợ lý ảo của Mobile City. Hãy để tôi được phục vụ bạn!`;
      this.addMessage(greeting, 'bot');
      this.widgetInput.focus();
      this.currentChatId = null;
    }
    
    skipCustomerInfo() {
      this.customerInfo.collected = true;
      this.hideCustomerInfoForm();
      this.addMessage('Xin chào! Tôi là trợ lý ảo của Mobile City. Hãy để tôi được phục vụ bạn!', 'bot');
      this.widgetInput.focus();
      this.currentChatId = null;
    }
    
    updateWidgetSubtitle() {
      const subtitleElement = document.getElementById('mobilecity-widget-subtitle');
      if (!subtitleElement) return;
      
      if (this.customerInfo.collected && (this.customerInfo.name || this.customerInfo.phone)) {
        let subtitle = 'Trực tuyến';
        if (this.customerInfo.name) {
          subtitle += ` • ${this.customerInfo.name}`;
        }
        if (this.customerInfo.phone) {
          subtitle += ` • 📞 ${this.customerInfo.phone}`;
        }
        subtitleElement.textContent = subtitle;
      } else {
        subtitleElement.textContent = 'Trực tuyến • Hãy để tôi được phục vụ bạn';
      }
    }
    
    clearSession(event) {
      if (event) {
        event.preventDefault();
        event.stopPropagation();
      }
      
      if (!confirm('Bạn có chắc chắn muốn xóa session hiện tại và bắt đầu cuộc trò chuyện mới?')) {
        return;
      }
      
      this.sessionCleared = true;
      
      if (this.wsClient) {
        this.wsClient.disconnect();
      }
      
      if (this.widgetMessages) {
        this.widgetMessages.innerHTML = '';
      }
      
      this.currentChatId = this.generateSessionId();
      
      if (this.config.useDashboardSync) {
        this.dashboardUserId = 'user_' + this.randomString(16);
        localStorage.setItem('mobilecity_dashboard_user_id', this.dashboardUserId);
        this.dashboardSessionId = `${this.config.channel}:${this.dashboardUserId}`;
      }
      
      this.resetDashboardTracking();
      this.displayedMessageIds.clear();
      this.messageDisplayCache.clear();
      
      this.customerInfo = { name: '', phone: '', collected: false };
      this.updateWidgetSubtitle();
      
      this.addMessage('Xin chào! Tôi là trợ lý ảo của Mobile City. Tôi có thể giúp gì cho bạn hôm nay?', 'bot');
      
      setTimeout(() => {
        this.sessionCleared = false;
      }, 5000);
    }
    
    resetDashboardTracking() {
      this.displayedMessageIds.clear();
      this.lastMessageTimestamp = new Date().toISOString();
    }
    
    showNotificationBubble() {
      if (!this.isWidgetOpen && this.notificationBubble && this.widgetToggle) {
        this.notificationBubble.style.display = 'block';
        // Add pulse animation to button
        this.widgetToggle.classList.add('pulse');
      }
    }
    
    hideNotificationBubble() {
      if (this.notificationBubble) {
        this.notificationBubble.style.display = 'none';
      }
      // Remove pulse animation
      if (this.widgetToggle) {
        this.widgetToggle.classList.remove('pulse');
      }
    }
  }

  // ===== INITIALIZATION =====
  function init() {
    // Check if already initialized
    if (window.mobilecityWidget) {
      console.warn('Mobile City Widget already initialized');
      return;
    }
    
    // Wait for DOM
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', () => {
        window.mobilecityWidget = new MobileCityWidget(CONFIG);
      });
    } else {
      window.mobilecityWidget = new MobileCityWidget(CONFIG);
    }
    
    // Show notification after delay
    setTimeout(() => {
      if (window.mobilecityWidget && !window.mobilecityWidget.isWidgetOpen) {
        window.mobilecityWidget.showNotificationBubble();
      }
    }, 2000);
  }
  
  // Auto-initialize
  init();
  
  // Export for manual initialization if needed
  window.MobileCityWidget = MobileCityWidget;
  
})();

