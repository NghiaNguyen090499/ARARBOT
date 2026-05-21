# 🚀 SSE Quick Start Guide

## ⚡ 5-Minute Setup

### Step 1: Verify Backend Changes ✅
```bash
# Check if SSE endpoint is added
grep -n "api_messages_sse" core/views.py
grep -n "messages/sse" core/urls.py
```

**Expected Output:**
```
core/views.py:812:def api_messages_sse(request):
core/urls.py:24:path('api_dashboard/messages/sse/', views.api_messages_sse, name='api_messages_sse'),
```

### Step 2: Restart Django Server
```bash
# Kill existing server (if running)
# Ctrl+C

# Start new server
python manage.py runserver
```

### Step 3: Open SSE Demo
```
http://localhost:8000/chat-test-demo-sse/
```

### Step 4: Test Real-time Messages

**Test A: Send User Message**
```
1. Type "hello" in input
2. Click Send
3. ✅ Message displays immediately
4. Check console: "✅ Message sent to backend"
```

**Test B: Send Agent Message**
```
1. Open dashboard: http://localhost:8000/
2. Find conversation
3. Send agent message: "I'll help you"
4. ✅ Message appears in chat widget in < 1 second
5. Check console: "📨 Received message: {direction: 'agent'}"
```

---

## 📊 What Changed

### Backend (core/views.py)
```python
# NEW: SSE endpoint
@require_bearer_token
@require_http_methods(["GET"])
def api_messages_sse(request):
    """Stream messages in real-time"""
    # ... implementation ...
```

### Frontend (chat-test-demo-sse.html)
```javascript
// NEW: EventSource instead of polling
const eventSource = new EventSource(
    '/api_dashboard/messages/sse/?session_id=web:user123'
);

eventSource.onmessage = (event) => {
    const message = JSON.parse(event.data);
    addMessage(message.text, 'bot');
};
```

---

## 🎯 Key Differences from Polling

| Feature | Polling | SSE |
|---------|---------|-----|
| **Latency** | 5 seconds | < 100ms |
| **Requests** | Every 5s | One connection |
| **Server Load** | High | Low |
| **Real-time** | ❌ No | ✅ Yes |

---

## 🧪 Console Logs to Expect

### When Connected:
```
🚀 Initializing SSE Chat Demo
Session ID: web:user_abc123def
🔌 Connecting to SSE...
✅ SSE Connected
```

### When Receiving Message:
```
📨 Received message: {
  id: 'abc123...',
  direction: 'agent',
  text: 'I will help you',
  ts: '2025-10-25T10:00:00Z'
}
✅ Displaying new message from: agent
```

### When Sending Message:
```
📤 Sending message: hello
✅ Message sent to backend
```

---

## 🔧 Troubleshooting

### Issue: "Connecting..." stays forever
**Solution:**
1. Check Django server is running
2. Check console for errors
3. Verify Bearer token is correct
4. Check network tab in DevTools

### Issue: Messages not appearing
**Solution:**
1. Check console for "📨 Received message"
2. Verify message direction is 'agent' or 'in'
3. Check if message ID is being deduplicated
4. Refresh page and try again

### Issue: Connection drops
**Solution:**
1. Frontend auto-reconnects after 3 seconds
2. Check network connection
3. Check Django server logs
4. Verify no firewall blocking SSE

---

## 📱 Browser DevTools

### Check Network Tab:
1. Open DevTools (F12)
2. Go to Network tab
3. Look for `/api_dashboard/messages/sse/`
4. Should show "pending" (streaming)
5. Type should be "eventsource"

### Check Console:
1. Open DevTools (F12)
2. Go to Console tab
3. Look for "✅ SSE Connected"
4. Look for "📨 Received message" logs

---

## 🚀 Production Deployment

### Step 1: Update Chat Widget
Replace polling code with SSE:

**Before (Polling):**
```javascript
setInterval(async () => {
    const result = await fetch('/api/messages?since=...');
    // ...
}, 5000);
```

**After (SSE):**
```javascript
const eventSource = new EventSource('/api/messages/sse/?session_id=...');
eventSource.onmessage = (event) => {
    const message = JSON.parse(event.data);
    // ...
};
```

### Step 2: Test in Production
```
1. Deploy code
2. Open chat widget
3. Send test message
4. Verify real-time delivery
5. Monitor server load
```

### Step 3: Monitor Performance
```
1. Check server CPU usage (should be lower)
2. Check network bandwidth (should be lower)
3. Check message latency (should be < 1 second)
4. Check error logs
```

---

## 📚 Files Modified

### Backend:
- ✅ `core/views.py` - Added `api_messages_sse()` function
- ✅ `core/urls.py` - Added SSE route

### Frontend:
- ✅ `core/templates/core/chat-test-demo-sse.html` - New SSE demo

### Documentation:
- ✅ `SSE_IMPLEMENTATION_GUIDE.md` - Full guide
- ✅ `SSE_QUICK_START.md` - This file

---

## ✅ Verification Checklist

- [ ] Django server running
- [ ] SSE endpoint accessible at `/api_dashboard/messages/sse/`
- [ ] Chat demo opens at `/chat-test-demo-sse/`
- [ ] User message sends successfully
- [ ] Agent message appears in < 1 second
- [ ] Console shows "✅ SSE Connected"
- [ ] No console errors
- [ ] Connection auto-reconnects on disconnect

---

## 🎉 Success Indicators

✅ **You'll know it's working when:**
1. Chat widget opens without errors
2. Status shows "Connected" (green dot)
3. User messages display immediately
4. Agent messages appear in < 1 second
5. Console shows "📨 Received message" logs
6. No "Connecting..." or "Disconnected" messages

---

## 🆘 Need Help?

### Check These Files:
1. `SSE_IMPLEMENTATION_GUIDE.md` - Full technical details
2. `core/views.py` - Backend implementation
3. `core/templates/core/chat-test-demo-sse.html` - Frontend implementation
4. Browser DevTools Console - Error messages

### Common Issues:
1. **Bearer token error** → Check token in DASHBOARD_CONFIG
2. **Connection refused** → Check Django server is running
3. **Messages not appearing** → Check console for errors
4. **High latency** → Check network connection

---

## 🚀 Next Steps

1. **Test SSE Demo** → Open `/chat-test-demo-sse/`
2. **Send Test Messages** → Verify real-time delivery
3. **Monitor Performance** → Check server load
4. **Update Production** → Deploy SSE to live chat widget
5. **Remove Polling** → Disable old polling code

---

**Status: ✅ SSE READY FOR TESTING**

**Real-time agent messages are now available! 🎉**

