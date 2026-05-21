/**
 * WebSocket Client for Real-time Chat
 * Handles connection, reconnection, ping/pong, and message deduplication.
 */
class WebSocketClient {
    constructor(sessionId, options) {
        options = options || {};
        this.sessionId = sessionId;
        this.options = {
            reconnectInterval: options.reconnectInterval || 5000,
            maxReconnectAttempts: options.maxReconnectAttempts || 10,
            pingInterval: options.pingInterval || 30000
        };

        this.ws = null;
        this.reconnectAttempts = 0;
        this.isConnected = false;
        this.isReconnecting = false;
        this.pingTimer = null;
        this.lastPing = null;

        this.onMessage = options.onMessage || function() {};
        this.onConnectionChange = options.onConnectionChange || function() {};
        this.onError = options.onError || function() {};

        this.receivedMessageIds = new Set();
        this.lastMessageTimestamp = null;
    }

    connect() {
        if (this.ws && this.ws.readyState === WebSocket.OPEN) {
            return;
        }

        try {
            var protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
            var wsUrl = protocol + '//' + window.location.host + '/ws/conversation/' + this.sessionId + '/';
            this.ws = new WebSocket(wsUrl);
            this.setupEventHandlers();
        } catch (error) {
            this.onError(error);
            this.scheduleReconnect();
        }
    }

    setupEventHandlers() {
        var self = this;

        this.ws.onopen = function() {
            self.isConnected = true;
            self.isReconnecting = false;
            self.reconnectAttempts = 0;
            self.onConnectionChange(true);
            self.startPingTimer();
            self.getRecentMessages();
        };

        this.ws.onmessage = function(event) {
            try {
                var data = JSON.parse(event.data);
                self.handleMessage(data);
            } catch (e) {
                // ignore parse errors
            }
        };

        this.ws.onclose = function(event) {
            self.isConnected = false;
            self.onConnectionChange(false);
            self.stopPingTimer();

            if (!self.isReconnecting && event.code !== 1000) {
                self.scheduleReconnect();
            }
        };

        this.ws.onerror = function(error) {
            self.onError(error);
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
                this.handleRecentMessages(data.messages || []);
                break;
            case 'error':
                this.onError(new Error(data.error));
                break;
        }
    }

    handleNewMessage(message) {
        if (!message.id) return;
        if (this.receivedMessageIds.has(message.id)) return;

        this.receivedMessageIds.add(message.id);
        this.lastMessageTimestamp = message.ts;
        this.onMessage(message);
    }

    handleRecentMessages(messages) {
        if (messages.length === 0) return;

        for (var i = 0; i < messages.length; i++) {
            var message = messages[i];
            if (!message.id) continue;
            if (!this.receivedMessageIds.has(message.id)) {
                this.receivedMessageIds.add(message.id);
                this.onMessage(message);
            }
        }

        this.lastMessageTimestamp = messages[messages.length - 1].ts;
    }

    send(data) {
        if (this.ws && this.ws.readyState === WebSocket.OPEN) {
            this.ws.send(JSON.stringify(data));
            return true;
        }
        return false;
    }

    ping() {
        this.send({ type: 'ping', timestamp: new Date().toISOString() });
    }

    getRecentMessages(since) {
        this.send({ type: 'get_recent_messages', since: since || this.lastMessageTimestamp });
    }

    startPingTimer() {
        this.stopPingTimer();
        var self = this;
        this.pingTimer = setInterval(function() { self.ping(); }, this.options.pingInterval);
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

        var delay = this.options.reconnectInterval * Math.pow(2, this.reconnectAttempts - 1);
        var self = this;
        setTimeout(function() { self.connect(); }, delay);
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
