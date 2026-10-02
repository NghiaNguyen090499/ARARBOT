'use strict';

/**
 * Mobile City Chat Widget
 * Embeddable chat widget for customer support
 * Version: 1.0.0
 */

(function() {
  'use strict';
  
  // Prevent multiple initialization
  if (window.MobileCityWidget) {
    console.warn('Mobile City Widget already initialized');
    return;
  }

  // Widget Class
  class MobileCityWidget {
    constructor(config) {
      this.config = {
        flowiseUrl: config.flowiseUrl || 'https://chat.mobilecity.vn/api/v1/prediction/',
        flowId: config.flowId || '578b97cb-7363-4f31-bfc9-02747e8d0cb5',
        apiToken: config.apiToken || 'REQUIRED_FLOWISE_TOKEN_AT_RUNTIME',
        dashboardUrl: config.dashboardUrl || 'http://127.0.0.1:8000/api',
        dashboardToken: config.dashboardToken || 'REQUIRED_API_TOKEN_AT_RUNTIME',
        channel: config.channel || 'web',
        title: config.title || 'Trợ lý ảo Mobile City',
        subtitle: config.subtitle || 'Trực tuyến • Hãy để tôi được phục vụ bạn',
        welcomeMessage: config.welcomeMessage || 'Xin chào! Tôi là trợ lý ảo của Mobile City. Hãy để tôi được phục vụ bạn! Bạn cần hỗ trợ gì?',
        toggleImage: config.toggleImage || null,
        primaryColor: config.primaryColor || '#114473',
        enableDashboardSync: config.enableDashboardSync !== false,
        position: config.position || 'right', // 'right' or 'left'
        assetBaseUrl: config.assetBaseUrl || config.baseUrl || '',
      };
      
      this.state = {
        isOpen: false,
        isTyping: false,
        apiCallInProgress: false,
        currentChatId: null,
        lastResponseTime: 0,
        dashboardUserId: null,
        dashboardSessionId: null,
        displayedMessageIds: new Set(),
        lastDisplayedHash: null,
        lastDisplayTime: 0,
        lastMessageTimestamp: null,
        pollingInterval: null,
      };
      
      this.init();
    }
    
    init() {
      // Load CSS
      this.loadCSS();
      
      // Create widget HTML
      this.createWidget();
      
      // Setup event listeners
      this.setupEventListeners();
      
      // Initialize dashboard session
      if (this.config.enableDashboardSync) {
        this.ensureDashboardSession();
      }
      
      // Show notification after delay
      setTimeout(() => {
        this.showNotification();
      }, 2000);
    }
    
    loadCSS() {
      if (document.getElementById('mobilecity-widget-css')) return;
      
      const link = document.createElement('link');
      link.id = 'mobilecity-widget-css';
      link.rel = 'stylesheet';
      link.href = this.assetUrl('/static/css/chat-widget.css');
      document.head.appendChild(link);
    }

    assetUrl(path) {
      const base = String(this.config.assetBaseUrl || '').replace(/\/$/, '');
      return base + path;
    }
    
    createWidget() {
      const container = document.createElement('div');
      container.id = 'mobilecity-chat-widget';
      container.className = 'mobilecity-widget ' + (this.config.position === 'left' ? 'left' : 'right');
      container.style.setProperty('--mc-primary', this.config.primaryColor);
      
      const toggleImage = this.config.toggleImage || 'data:image/svg+xml;base64,PHN2ZyB3aWR0aD0iNjQiIGhlaWdodD0iNjQiIHZpZXdCb3g9IjAgMCA2NCA2NCIgZmlsbD0ibm9uZSIgeG1sbnM9Imh0dHA6Ly93d3cudzMub3JnLzIwMDAvc3ZnIj4KICA8Y2lyY2xlIGN4PSIzMiIgY3k9IjMyIiByPSIzMiIgZmlsbD0iIzRmNDZlNSIvPgogIDxwYXRoIGQ9Ik0yMCAyNmg4djhIMjB6TTM2IDI2aDh2OGgtOHpNMjAgNDJoMjR2NGgtMjR6IiBmaWxsPSIjZmZmIi8+Cjwvc3ZnPg==';

      const make = (tag, className, text) => {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;
        return node;
      };

      const toggle = make('button', 'widget-toggle');
      toggle.type = 'button';
      toggle.id = 'mc-widget-toggle';
      toggle.setAttribute('aria-label', 'Mở khung chat tư vấn');
      toggle.setAttribute('aria-expanded', 'false');
      toggle.title = 'Chat với Mobile City';

      const image = document.createElement('img');
      image.src = toggleImage;
      image.alt = 'Chat';
      image.style.width = '100%';
      image.style.height = '100%';
      image.style.objectFit = 'contain';
      toggle.appendChild(image);

      const notification = make('div', 'notification-bubble', 'Nhấn vào đây để mình tư vấn!');
      notification.id = 'mc-notification';

      const widgetContainer = make('div', 'widget-container');
      widgetContainer.id = 'mc-widget-container';

      const header = make('div', 'widget-header');
      const headerIdentity = make('div', 'widget-header-identity');
      const agentAvatar = make('div', 'widget-agent-avatar', 'MC');
      const headerText = make('div', 'widget-header-copy');
      const title = make('div', 'widget-title');
      title.appendChild(document.createTextNode(this.config.title));

      const status = make('span', 'connection-status online');
      status.id = 'mc-connection-status';

      const subtitle = make('div', 'widget-subtitle');
      subtitle.appendChild(status);
      subtitle.appendChild(document.createTextNode(this.config.subtitle));
      const close = make('button', 'widget-close', '\u00d7');
      close.type = 'button';
      close.id = 'mc-widget-close';
      close.setAttribute('aria-label', 'Đóng khung chat');
      close.title = 'Đóng';

      headerText.appendChild(title);
      headerText.appendChild(subtitle);
      headerIdentity.appendChild(agentAvatar);
      headerIdentity.appendChild(headerText);
      header.appendChild(headerIdentity);
      header.appendChild(close);

      const messages = make('div', 'widget-messages');
      messages.id = 'mc-messages';

      const inputContainer = make('div', 'widget-input-container');
      const quickActions = make('div', 'widget-quick-actions');
      [
        ['Tôi muốn xem sản phẩm phù hợp', 'Tư vấn máy'],
        ['Tôi muốn tra cứu đơn hàng', 'Tra đơn'],
        ['Có khuyến mãi gì hôm nay?', 'Khuyến mãi'],
        ['Tôi muốn gặp nhân viên tư vấn', 'Gặp nhân viên']
      ].forEach(([message, label]) => {
        const chip = make('button', 'quick-chip', label);
        chip.type = 'button';
        chip.setAttribute('data-message', message);
        quickActions.appendChild(chip);
      });

      const inputRow = make('div', 'widget-input-row');
      const input = document.createElement('input');
      input.type = 'text';
      input.className = 'widget-input';
      input.id = 'mc-input';
      input.placeholder = 'Nhập câu hỏi về sản phẩm, đơn hàng...';
      input.setAttribute('aria-label', 'Nội dung tin nhắn');

      const send = make('button', 'widget-send');
      send.type = 'button';
      send.id = 'mc-send';
      send.setAttribute('aria-label', 'Gửi tin nhắn');
      send.title = 'Gửi';
      send.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M4.4 12.75a.75.75 0 0 1 0-1.5h12.79l-5.22-5.22a.75.75 0 0 1 1.06-1.06l6.5 6.5a.75.75 0 0 1 0 1.06l-6.5 6.5a.75.75 0 1 1-1.06-1.06l5.22-5.22H4.4Z"></path></svg><span class="widget-send-text">Gửi</span>';

      inputRow.appendChild(input);
      inputRow.appendChild(send);
      inputContainer.appendChild(quickActions);
      inputContainer.appendChild(inputRow);

      widgetContainer.appendChild(header);
      widgetContainer.appendChild(messages);
      widgetContainer.appendChild(inputContainer);

      container.appendChild(toggle);
      container.appendChild(notification);
      container.appendChild(widgetContainer);
      
      document.body.appendChild(container);
      
      // Store references
      this.elements = {
        container: container,
        toggle: document.getElementById('mc-widget-toggle'),
        close: document.getElementById('mc-widget-close'),
        widgetContainer: document.getElementById('mc-widget-container'),
        messages: document.getElementById('mc-messages'),
        input: document.getElementById('mc-input'),
        sendBtn: document.getElementById('mc-send'),
        notification: document.getElementById('mc-notification'),
        connectionStatus: document.getElementById('mc-connection-status'),
      };
    }
    
    setupEventListeners() {
      // Toggle widget
      this.elements.toggle.addEventListener('click', () => this.toggleWidget());
      this.elements.close.addEventListener('click', () => this.toggleWidget());
      
      // Send message
      this.elements.sendBtn.addEventListener('click', () => this.sendMessage());
      this.elements.input.addEventListener('keypress', (e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          this.sendMessage();
        }
      });
      
      // Quick actions
      this.elements.container.querySelectorAll('.quick-chip').forEach(chip => {
        chip.addEventListener('click', () => {
          const message = chip.getAttribute('data-message');
          this.elements.input.value = message;
          this.sendMessage();
        });
      });
    }
    
    toggleWidget() {
      this.state.isOpen = !this.state.isOpen;
      
      if (this.state.isOpen) {
        this.hideNotification();
        this.elements.widgetContainer.classList.add('show');
        this.elements.toggle.classList.add('minimize');
        this.elements.toggle.setAttribute('aria-expanded', 'true');
        this.elements.toggle.setAttribute('aria-label', 'Ẩn khung chat tư vấn');
        this.elements.input.focus();
        
        // Add welcome message if first time
        if (this.elements.messages.children.length === 0) {
          this.addMessage(this.config.welcomeMessage, 'bot');
          this.state.currentChatId = null;
          
          if (this.config.enableDashboardSync) {
            this.resetDashboardTracking();
          }
        }
        
        // Start polling
        if (this.config.enableDashboardSync) {
          this.startDashboardPolling();
        }
      } else {
        this.elements.widgetContainer.classList.remove('show');
        this.elements.toggle.classList.remove('minimize');
        this.elements.toggle.setAttribute('aria-expanded', 'false');
        this.elements.toggle.setAttribute('aria-label', 'Mở khung chat tư vấn');
        this.stopDashboardPolling();
        
        setTimeout(() => this.showNotification(), 1000);
      }
    }
    
    addMessage(text, sender = 'bot') {
      const messageId = 'msg_' + Date.now() + '_' + Math.random().toString(36).substr(2, 9);
      
      const messageDiv = document.createElement('div');
      messageDiv.className = 'message ' + (sender === 'user' ? 'user' : 'bot');
      messageDiv.id = messageId;

      if (sender !== 'user') {
        const avatar = document.createElement('div');
        avatar.className = 'message-avatar';
        avatar.textContent = 'MC';
        messageDiv.appendChild(avatar);
      }

      const messageBody = document.createElement('div');
      messageBody.className = 'message-body';
      
      const bubbleDiv = document.createElement('div');
      bubbleDiv.className = 'message-bubble ' + (sender === 'user' ? 'user' : 'bot');
      
      if (sender === 'bot') {
        this.appendFormattedText(bubbleDiv, text);
      } else {
        bubbleDiv.textContent = text.trim();
      }
      
      const meta = document.createElement('div');
      meta.className = 'message-meta';
      meta.textContent = (sender === 'user' ? 'Bạn' : 'Mobile City') + ' • ' + this.formatTime(new Date());

      messageBody.appendChild(bubbleDiv);
      messageBody.appendChild(meta);
      messageDiv.appendChild(messageBody);
      this.elements.messages.appendChild(messageDiv);
      
      // Scroll to bottom
      setTimeout(() => {
        this.elements.messages.scrollTo({
          top: this.elements.messages.scrollHeight,
          behavior: 'smooth'
        });
      }, 100);
    }
    
    appendFormattedText(node, text) {
      const parts = String(text || '').replace(/\\n/g, '\n').split('\n');
      parts.forEach((part, index) => {
        if (index > 0) {
          node.appendChild(document.createElement('br'));
        }
        node.appendChild(document.createTextNode(part));
      });
    }

    formatTime(date) {
      try {
        return date.toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' });
      } catch (e) {
        return '';
      }
    }
    
    async sendMessage() {
      const text = this.elements.input.value.trim();
      if (!text || this.state.isTyping || this.state.apiCallInProgress) return;
      
      this.state.apiCallInProgress = true;
      this.addMessage(text, 'user');
      this.elements.input.value = '';
      this.elements.sendBtn.disabled = true;
      
      this.showTypingIndicator();
      
      try {
        // Send to dashboard
        if (this.config.enableDashboardSync) {
          await this.dashboardSendInbound(text);
        }
        
        // Check conversation mode
        let conversationMode = 'bot';
        if (this.config.enableDashboardSync) {
          try {
            const convInfo = await this.dashboardGetConversation();
            if (convInfo && convInfo.conversation) {
              conversationMode = convInfo.conversation.mode;
            }
          } catch (e) {
            console.warn('Failed to get conversation mode:', e);
          }
        }
        
        // Call Flowise if bot mode
        if (conversationMode === 'bot') {
          const response = await this.callFlowiseAPI(text);
          this.hideTypingIndicator();
          
          const formattedResponse = response.text;
          await new Promise(resolve => setTimeout(resolve, 300));
          this.addMessage(formattedResponse, 'bot');
          
          // Track message
          const messageHash = this.createMessageHash(formattedResponse, 'bot');
          this.state.displayedMessageIds.add(messageHash);
          
          // Send bot response to dashboard
          if (this.config.enableDashboardSync) {
            const result = await this.dashboardSendOutbound(formattedResponse);
            if (result && result.message_id) {
              this.state.displayedMessageIds.add(result.message_id);
            }
          }
        } else {
          this.hideTypingIndicator();
          this.addMessage('Nhân viên đang xem tin nhắn của bạn và sẽ phản hồi ngay.', 'bot');
        }
      } catch (error) {
        console.error('Send message error:', error);
        this.hideTypingIndicator();
        this.addMessage('Xin lỗi, có lỗi xảy ra. Vui lòng thử lại.', 'bot');
      } finally {
        this.state.apiCallInProgress = false;
        this.elements.sendBtn.disabled = false;
        this.elements.input.focus();
      }
    }
    
    showTypingIndicator() {
      if (this.state.isTyping) return;
      
      this.state.isTyping = true;
      const indicator = document.createElement('div');
      indicator.className = 'message bot typing-message';
      indicator.id = 'mc-typing-indicator';
      const avatar = document.createElement('div');
      avatar.className = 'message-avatar';
      avatar.textContent = 'MC';
      const body = document.createElement('div');
      body.className = 'message-body';
      const typing = document.createElement('div');
      typing.className = 'typing-indicator';
      const dots = document.createElement('span');
      dots.className = 'typing-dots';
      for (let i = 0; i < 3; i++) {
        dots.appendChild(document.createElement('span'));
      }
      const label = document.createElement('span');
      label.textContent = 'Đang tìm câu trả lời phù hợp';
      typing.appendChild(dots);
      typing.appendChild(label);
      body.appendChild(typing);
      indicator.appendChild(avatar);
      indicator.appendChild(body);
      
      this.elements.messages.appendChild(indicator);
      this.elements.messages.scrollTop = this.elements.messages.scrollHeight;
    }
    
    hideTypingIndicator() {
      const indicator = document.getElementById('mc-typing-indicator');
      if (indicator) {
        indicator.remove();
      }
      this.state.isTyping = false;
    }
    
    async callFlowiseAPI(question) {
      const url = `${this.config.flowiseUrl}${this.config.flowId}`;
      
      const requestBody = {
        question: question,
        overrideConfig: {
          sessionId: this.state.currentChatId || this.generateSessionId()
        }
      };
      
      const response = await fetch(url, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Accept': 'application/json',
          'Authorization': `Bearer ${this.config.apiToken}`
        },
        body: JSON.stringify(requestBody)
      });
      
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }
      
      const data = await response.json();
      
      if (data.sessionId) {
        this.state.currentChatId = data.sessionId;
      }
      
      let responseText = data.text || data.answer || data.response || '';
      responseText = responseText.replace(/\\n/g, '\n').trim();
      
      return { text: responseText };
    }
    
    generateSessionId() {
      return 'chat_' + Date.now() + '_' + Math.random().toString(36).substr(2, 9);
    }
    
    showNotification() {
      if (!this.state.isOpen) {
        this.elements.notification.style.display = 'block';
        this.elements.toggle.classList.add('pulse');
        
        setTimeout(() => {
          if (!this.state.isOpen) {
            this.hideNotification();
          }
        }, 8000);
      }
    }
    
    hideNotification() {
      this.elements.notification.classList.add('fadeOut');
      setTimeout(() => {
        this.elements.notification.style.display = 'none';
        this.elements.notification.classList.remove('fadeOut');
      }, 500);
      this.elements.toggle.classList.remove('pulse');
    }
    
    // Dashboard integration functions
    randomString(len = 12) {
      const chars = 'abcdefghijklmnopqrstuvwxyz0123456789';
      let s = '';
      for (let i = 0; i < len; i++) {
        s += chars[Math.floor(Math.random() * chars.length)];
      }
      return s;
    }
    
    createMessageHash(text, sender = 'bot') {
      const normalized = text.replace(/\s+/g, ' ').trim();
      let hash = 0;
      for (let i = 0; i < normalized.length; i++) {
        const char = normalized.charCodeAt(i);
        hash = ((hash << 5) - hash) + char;
        hash = hash & hash;
      }
      return `${sender}_${Math.abs(hash)}`;
    }
    
    ensureDashboardSession() {
      try {
        this.state.dashboardUserId = localStorage.getItem('mc_dashboard_user_id');
        if (!this.state.dashboardUserId) {
          this.state.dashboardUserId = 'user_' + this.randomString(16);
          localStorage.setItem('mc_dashboard_user_id', this.state.dashboardUserId);
        }
        this.state.dashboardSessionId = `${this.config.channel}:${this.state.dashboardUserId}`;
      } catch (e) {
        this.state.dashboardUserId = 'user_' + this.randomString(16);
        this.state.dashboardSessionId = `${this.config.channel}:${this.state.dashboardUserId}`;
      }
    }
    
    async dashboardSendInbound(text) {
      const url = `${this.config.dashboardUrl}/inbound`;
      const body = {
        channel: this.config.channel,
        user_id: this.state.dashboardUserId,
        session_id: this.state.dashboardSessionId,
        message: {
          type: 'text',
          text: text,
          attachments: []
        },
        timestamp: Date.now(),
        raw: {
          source: 'chat-widget',
          page_url: window.location.href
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
    }
    
    async dashboardSendOutbound(text) {
      const url = `${this.config.dashboardUrl}/inbound`;
      const body = {
        channel: this.config.channel,
        user_id: 'bot',
        session_id: this.state.dashboardSessionId,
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
    }
    
    async dashboardGetConversation() {
      const url = `${this.config.dashboardUrl}/conversation?session_id=${encodeURIComponent(this.state.dashboardSessionId)}`;
      const res = await fetch(url, {
        headers: {
          'Authorization': `Bearer ${this.config.dashboardToken}`
        }
      });
      
      if (!res.ok) return null;
      return await res.json();
    }
    
    async dashboardGetMessages(sinceTs = null) {
      let url = `${this.config.dashboardUrl}/messages?session_id=${encodeURIComponent(this.state.dashboardSessionId)}`;
      if (sinceTs) {
        url += `&since=${sinceTs}`;
      }
      
      const res = await fetch(url, {
        headers: {
          'Authorization': `Bearer ${this.config.dashboardToken}`
        }
      });
      
      if (!res.ok) throw new Error('get_messages ' + res.status);
      return await res.json();
    }
    
    startDashboardPolling() {
      if (this.state.pollingInterval) {
        clearInterval(this.state.pollingInterval);
      }
      
      this.state.pollingInterval = setInterval(async () => {
        if (!this.state.isOpen) return;
        
        try {
          const result = await this.dashboardGetMessages(this.state.lastMessageTimestamp);
          
          if (result && result.messages && result.messages.length > 0) {
            result.messages.forEach(msg => {
              if (msg.direction === 'agent') return;
              if (msg.direction === 'out') {
                // ✅ PRIMARY DEDUPLICATION: Use message ID only
                const isDuplicateById = this.state.displayedMessageIds.has(msg.id);

                if (!isDuplicateById) {
                  this.addMessage(msg.text, 'bot');
                  this.state.displayedMessageIds.add(msg.id);
                  this.state.lastMessageTimestamp = msg.ts;
                }
              }
            });
          }
        } catch (err) {
          console.warn('Polling error:', err);
        }
      }, 5000);
    }
    
    stopDashboardPolling() {
      if (this.state.pollingInterval) {
        clearInterval(this.state.pollingInterval);
        this.state.pollingInterval = null;
      }
    }
    
    resetDashboardTracking() {
      this.state.displayedMessageIds.clear();
      this.state.lastDisplayedHash = null;
      this.state.lastDisplayTime = 0;
      this.state.lastMessageTimestamp = new Date().toISOString();
    }
  }
  
  // Initialize widget when DOM is ready
  function initWidget(config) {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', () => {
        window.MobileCityWidget = new MobileCityWidget(config);
      });
    } else {
      window.MobileCityWidget = new MobileCityWidget(config);
    }
  }
  
  // Expose init function
  window.initMobileCityWidget = initWidget;
})();
