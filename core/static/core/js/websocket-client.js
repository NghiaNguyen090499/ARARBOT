/**
 * WebSocket Client for Real-time Chat
 * Thay thế polling bằng WebSocket để tránh duplicate messages
 */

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
        
        // Event handlers
        this.onMessage = options.onMessage || (() => {});
        this.onConnectionChange = options.onConnectionChange || (() => {});
        this.onError = options.onError || (() => {});
        
        // Message tracking để tránh duplicate
        this.receivedMessageIds = new Set();
        this.lastMessageTimestamp = null;
        
        console.log('🔌 WebSocket Client initialized for session:', sessionId);
    }
    
    connect() {
        if (this.ws && this.ws.readyState === WebSocket.OPEN) {
            console.log('⚠️ WebSocket already connected');
            return;
        }
        
        try {
            const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
            const wsUrl = `${protocol}//${window.location.host}/ws/conversation/${this.sessionId}/`;
            
            console.log('🔌 Connecting to WebSocket:', wsUrl);
            
            this.ws = new WebSocket(wsUrl);
            this.setupEventHandlers();
            
        } catch (error) {
            console.error('❌ WebSocket connection error:', error);
            this.onError(error);
            this.scheduleReconnect();
        }
    }
    
    setupEventHandlers() {
        this.ws.onopen = (event) => {
            console.log('✅ WebSocket connected');
            this.isConnected = true;
            this.isReconnecting = false;
            this.reconnectAttempts = 0;
            this.onConnectionChange(true);
            
            // Start ping timer
            this.startPingTimer();
            
            // Request recent messages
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
            console.log('❌ WebSocket disconnected:', event.code, event.reason);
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
        console.log('📨 WebSocket message received:', data);
        
        switch (data.type) {
            case 'connection':
                console.log('✅ Connection confirmed:', data.message);
                break;
                
            case 'pong':
                this.lastPing = new Date(data.timestamp);
                console.log('🏓 Pong received');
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
                
            default:
                console.log('⚠️ Unknown message type:', data.type);
        }
    }
    
    handleNewMessage(message) {
        // Kiểm tra duplicate message
        if (this.receivedMessageIds.has(message.id)) {
            console.log('⚠️ Duplicate message ignored:', message.id);
            return;
        }
        
        // Track message
        this.receivedMessageIds.add(message.id);
        this.lastMessageTimestamp = message.ts;
        
        console.log('✅ New message received:', message);
        this.onMessage(message);
    }
    
    handleRecentMessages(messages) {
        console.log('📜 Recent messages received:', messages.length);
        
        // Process messages in order
        messages.forEach(message => {
            if (!this.receivedMessageIds.has(message.id)) {
                this.receivedMessageIds.add(message.id);
                this.onMessage(message);
            }
        });
        
        // Update last timestamp
        if (messages.length > 0) {
            this.lastMessageTimestamp = messages[messages.length - 1].ts;
        }
    }
    
    send(data) {
        if (this.ws && this.ws.readyState === WebSocket.OPEN) {
            this.ws.send(JSON.stringify(data));
            return true;
        } else {
            console.warn('⚠️ WebSocket not connected, cannot send message');
            return false;
        }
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
            console.log('❌ Max reconnection attempts reached');
            return;
        }
        
        this.isReconnecting = true;
        this.reconnectAttempts++;
        
        const delay = this.options.reconnectInterval * Math.pow(2, this.reconnectAttempts - 1);
        console.log(`🔄 Reconnecting in ${delay}ms (attempt ${this.reconnectAttempts})`);
        
        setTimeout(() => {
            this.connect();
        }, delay);
    }
    
    disconnect() {
        console.log('🔌 Disconnecting WebSocket');
        this.isReconnecting = true;
        this.stopPingTimer();
        
        if (this.ws) {
            this.ws.close(1000, 'Client disconnect');
            this.ws = null;
        }
        
        this.isConnected = false;
        this.onConnectionChange(false);
    }
    
    getConnectionStatus() {
        return {
            connected: this.isConnected,
            reconnecting: this.isReconnecting,
            reconnectAttempts: this.reconnectAttempts,
            lastPing: this.lastPing,
            receivedMessages: this.receivedMessageIds.size
        };
    }
}

// Export for use in other files
if (typeof module !== 'undefined' && module.exports) {
    module.exports = WebSocketClient;
} else {
    window.WebSocketClient = WebSocketClient;
}

