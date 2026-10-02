'use strict';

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
            maxReconnectDelay: options.maxReconnectDelay || 30000,
            pingInterval: options.pingInterval || 25000,
            heartbeatTimeout: options.heartbeatTimeout || 15000,
            maxTrackedMessages: options.maxTrackedMessages || 1000,
            path: options.path || null,
            requestRecentOnConnect: options.requestRecentOnConnect !== false
        };

        this.ws = null;
        this.reconnectAttempts = 0;
        this.isConnected = false;
        this.isReconnecting = false;
        this.pingTimer = null;
        this.heartbeatTimer = null;
        this.reconnectTimer = null;
        this.lastPing = null;
        this.manualDisconnect = false;

        this.onMessage = options.onMessage || function() {};
        this.onConnectionChange = options.onConnectionChange || function() {};
        this.onError = options.onError || function() {};
        this.onEvent = options.onEvent || function() {};

        this.receivedMessageIds = new Set();
        this.lastMessageTimestamp = null;

        this.handleOnline = this.handleOnline.bind(this);
        this.handleOffline = this.handleOffline.bind(this);
        window.addEventListener('online', this.handleOnline);
        window.addEventListener('offline', this.handleOffline);
    }

    connect() {
        if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
            return;
        }

        if (!window.navigator.onLine) {
            this.notifyConnection(false, 'offline');
            return;
        }

        try {
            this.clearReconnectTimer();
            this.manualDisconnect = false;
            var protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
            var path = this.options.path || ('/ws/conversation/' + encodeURIComponent(this.sessionId) + '/');
            var wsUrl = protocol + '//' + window.location.host + path;
            this.ws = new WebSocket(wsUrl);
            this.setupEventHandlers();
            this.notifyConnection(false, this.reconnectAttempts ? 'reconnecting' : 'connecting');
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
            self.notifyConnection(true, 'connected');
            self.startPingTimer();
            if (self.options.requestRecentOnConnect) self.getRecentMessages();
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
            self.ws = null;
            self.notifyConnection(false, self.closeReason(event));
            self.stopPingTimer();

            if (!self.manualDisconnect && event.code !== 1000 && event.code !== 4401 && event.code !== 4404) {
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
                this.clearHeartbeatTimer();
                break;
            case 'ping':
                this.send({ type: 'pong', timestamp: new Date().toISOString() });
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
            default:
                this.onEvent(data);
                break;
        }
    }

    handleNewMessage(message) {
        if (!message.id) return;
        if (this.receivedMessageIds.has(message.id)) return;

        this.receivedMessageIds.add(message.id);
        this.pruneTrackedMessages();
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
                this.pruneTrackedMessages();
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
        if (!this.send({ type: 'ping', timestamp: new Date().toISOString() })) return;
        this.clearHeartbeatTimer();
        var self = this;
        this.heartbeatTimer = setTimeout(function() {
            if (self.ws && self.ws.readyState === WebSocket.OPEN) {
                self.ws.close(4000, 'Heartbeat timeout');
            }
        }, this.options.heartbeatTimeout);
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
        this.clearHeartbeatTimer();
    }

    scheduleReconnect() {
        if (this.manualDisconnect || this.reconnectTimer || !window.navigator.onLine) {
            return;
        }

        if (this.reconnectAttempts >= this.options.maxReconnectAttempts) {
            this.isReconnecting = false;
            this.notifyConnection(false, 'exhausted');
            return;
        }

        this.isReconnecting = true;
        this.reconnectAttempts++;

        var exponentialDelay = this.options.reconnectInterval * Math.pow(2, this.reconnectAttempts - 1);
        var delay = Math.min(exponentialDelay, this.options.maxReconnectDelay);
        delay += Math.floor(Math.random() * Math.min(1000, delay * 0.2));
        var self = this;
        this.notifyConnection(false, 'reconnecting', { delay: delay });
        this.reconnectTimer = setTimeout(function() {
            self.reconnectTimer = null;
            self.isReconnecting = false;
            self.connect();
        }, delay);
    }

    disconnect() {
        this.manualDisconnect = true;
        this.isReconnecting = false;
        this.clearReconnectTimer();
        this.stopPingTimer();

        if (this.ws) {
            this.ws.close(1000, 'Client disconnect');
            this.ws = null;
        }

        this.isConnected = false;
        this.notifyConnection(false, 'disconnected');
    }

    destroy() {
        this.disconnect();
        window.removeEventListener('online', this.handleOnline);
        window.removeEventListener('offline', this.handleOffline);
        this.receivedMessageIds.clear();
    }

    handleOnline() {
        if (!this.isConnected && !this.manualDisconnect) {
            this.reconnectAttempts = 0;
            this.connect();
        }
    }

    handleOffline() {
        this.clearReconnectTimer();
        this.notifyConnection(false, 'offline');
    }

    notifyConnection(connected, state, extra) {
        this.onConnectionChange(connected, Object.assign({
            state: state,
            attempt: this.reconnectAttempts,
            maxAttempts: this.options.maxReconnectAttempts
        }, extra || {}));
    }

    closeReason(event) {
        if (!window.navigator.onLine) return 'offline';
        if (event.code === 4401) return 'unauthorized';
        if (event.code === 4404) return 'not_found';
        if (event.code === 1000) return 'disconnected';
        return 'reconnecting';
    }

    clearReconnectTimer() {
        if (this.reconnectTimer) {
            clearTimeout(this.reconnectTimer);
            this.reconnectTimer = null;
        }
    }

    clearHeartbeatTimer() {
        if (this.heartbeatTimer) {
            clearTimeout(this.heartbeatTimer);
            this.heartbeatTimer = null;
        }
    }

    pruneTrackedMessages() {
        while (this.receivedMessageIds.size > this.options.maxTrackedMessages) {
            var oldest = this.receivedMessageIds.values().next().value;
            this.receivedMessageIds.delete(oldest);
        }
    }

    getConnectionStatus() {
        return {
            connected: this.isConnected,
            reconnecting: this.isReconnecting,
            reconnectAttempts: this.reconnectAttempts,
            lastPing: this.lastPing,
            state: this.isConnected ? 'connected' : (window.navigator.onLine ? (this.isReconnecting ? 'reconnecting' : 'disconnected') : 'offline'),
            receivedMessages: this.receivedMessageIds.size
        };
    }
}
