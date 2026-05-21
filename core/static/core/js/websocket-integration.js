/**
 * WebSocket Integration for Chat Dashboard
 * Thay thế polling bằng WebSocket trong chat-test-demo-product.html
 */

class WebSocketIntegration {
    constructor(options = {}) {
        this.sessionId = options.sessionId || 'web:demo123';
        this.onNewMessage = options.onNewMessage || (() => {});
        this.onConnectionChange = options.onConnectionChange || (() => {});
        this.onError = options.onError || (() => {});
        
        this.wsClient = null;
        this.isWidgetOpen = false;
        this.displayedMessageIds = new Set();
        
        console.log('🔌 WebSocket Integration initialized');
    }
    
    initialize() {
        // Tạo WebSocket client
        this.wsClient = new WebSocketClient(this.sessionId, {
            onMessage: (message) => {
                this.handleNewMessage(message);
            },
            onConnectionChange: (connected) => {
                this.onConnectionChange(connected);
            },
            onError: (error) => {
                this.onError(error);
            }
        });
        
        // Connect khi widget mở
        this.connect();
    }
    
    connect() {
        if (this.wsClient) {
            this.wsClient.connect();
        }
    }
    
    disconnect() {
        if (this.wsClient) {
            this.wsClient.disconnect();
        }
    }
    
    handleNewMessage(message) {
        console.log('📨 WebSocket message received:', message);
        
        // Kiểm tra duplicate
        if (this.displayedMessageIds.has(message.id)) {
            console.log('⚠️ Duplicate message ignored:', message.id);
            return;
        }
        
        // Track message
        this.displayedMessageIds.add(message.id);
        
        // Chỉ hiển thị messages từ agent hoặc bot (không phải từ user)
        if (message.direction === 'agent' || message.direction === 'bot') {
            console.log('✅ Displaying agent/bot message:', message.text);
            this.onNewMessage(message);
        }
    }
    
    // Method để thay thế startDashboardPolling
    startRealtimeUpdates() {
        console.log('🔄 Starting WebSocket real-time updates...');
        this.connect();
    }
    
    // Method để thay thế stopDashboardPolling
    stopRealtimeUpdates() {
        console.log('⏸️ Stopping WebSocket real-time updates...');
        this.disconnect();
    }
    
    // Method để thay thế dashboardGetMessages
    getRecentMessages(sinceTs = null) {
        if (this.wsClient) {
            this.wsClient.getRecentMessages(sinceTs);
        }
    }
    
    getConnectionStatus() {
        if (this.wsClient) {
            return this.wsClient.getConnectionStatus();
        }
        return { connected: false };
    }
}

// Function để tích hợp vào code hiện tại
function integrateWebSocketWithChat() {
    console.log('🔌 Integrating WebSocket with existing chat...');
    
    // Tạo WebSocket integration instance
    const wsIntegration = new WebSocketIntegration({
        sessionId: dashboardSessionId || 'web:demo123',
        onNewMessage: (message) => {
            // Hiển thị message từ agent/bot
            if (message.text) {
                addMessage(message.text, 'bot');
            }
        },
        onConnectionChange: (connected) => {
            console.log('WebSocket connection changed:', connected);
            // Có thể cập nhật UI status ở đây
        },
        onError: (error) => {
            console.error('WebSocket error:', error);
        }
    });
    
    // Thay thế polling functions
    window.startDashboardPolling = () => {
        console.log('🔄 Replacing polling with WebSocket...');
        wsIntegration.startRealtimeUpdates();
    };
    
    window.stopDashboardPolling = () => {
        console.log('⏸️ Stopping WebSocket updates...');
        wsIntegration.stopRealtimeUpdates();
    };
    
    window.dashboardGetMessages = (sinceTs) => {
        console.log('📜 Getting recent messages via WebSocket...');
        wsIntegration.getRecentMessages(sinceTs);
    };
    
    // Initialize WebSocket
    wsIntegration.initialize();
    
    console.log('✅ WebSocket integration complete!');
    return wsIntegration;
}

// Auto-initialize khi DOM ready
if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', integrateWebSocketWithChat);
} else {
    integrateWebSocketWithChat();
}

