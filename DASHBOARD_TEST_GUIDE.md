# Dashboard Test Tool - Complete Guide

## 📋 Overview

`dashboard-test-standalone.html` is a standalone HTML file that lets you test the Dashboard API without needing the chat widget. Use this to debug message deduplication issues.

## 🚀 Quick Start

1. **Open the file** in your browser:
   ```
   Open: dashboard-test-standalone.html
   ```

2. **Configure settings**:
   - Dashboard URL: `http://localhost:8000` (or your server)
   - API Token: Your Bearer token
   - Session ID: `web:test_user_123`
   - User ID: `test_user_123`

3. **Test connection**:
   - Click "🔗 Test Connection"
   - Should see: `✅ Connection successful`

## 🧪 Testing Workflow

### Step 1: Send a User Message
```
1. Enter message text: "Hello"
2. Click "📨 Send Message"
3. Check logs for: ✅ Message sent
```

### Step 2: Send a Bot Response
```
1. Enter bot response: "Hi there!"
2. Click "🤖 Send Bot Response"
3. Check logs for: ✅ Bot response sent
4. Note the message_id returned
```

### Step 3: Get All Messages
```
1. Click "📥 Get All Messages"
2. Should see both messages with their IDs
3. Example output:
   [0] IN: Hello (ID: abc123...)
   [1] OUT: Hi there! (ID: def456...)
```

### Step 4: Get New Messages (Polling)
```
1. Click "⏰ Get Current Timestamp"
2. Click "📥 Get New Messages (Since)"
3. Should see only messages after that timestamp
```

## 🔍 Debugging Message Deduplication

### Test Case 1: Same Message Content, Different IDs
```
1. Send message: "ok"
2. Get all messages → Note ID: abc123
3. Send another message: "ok"
4. Get all messages → Should see TWO "ok" messages with different IDs
5. Expected: Both display (different IDs)
```

### Test Case 2: Actual Duplicate (Same ID)
```
1. Send message: "test"
2. Get all messages → Note ID: xyz789
3. Get all messages again
4. Expected: Same message appears once (same ID filtered)
```

### Test Case 3: Bot Response Tracking
```
1. Send user message: "hello"
2. Send bot response: "hi"
3. Get all messages
4. Check that bot response has a message_id
5. Send bot response again: "hi"
6. Get all messages
7. Expected: Two "hi" messages with different IDs
```

## 📊 Understanding the Logs

### Success Messages ✅
```
✅ Connection successful
✅ Message sent
✅ Got 5 messages
✅ Bot response sent
```

### Error Messages ❌
```
❌ Connection failed: 401 Unauthorized
❌ Missing required fields
❌ Failed to send message
```

### Info Messages ℹ️
```
📨 Sending message: "Hello"
📥 Fetching all messages
🤖 Sending bot response
```

## 🛠️ Utilities

### Generate New Session ID
- Creates a unique session ID with timestamp
- Useful for testing multiple conversations

### Get Current Timestamp
- Fills the "Since" field with current ISO timestamp
- Use for testing "new messages" filtering

### Copy Last Message ID
- Copies the last message ID to clipboard
- Useful for debugging specific messages

## 🔧 API Endpoints Being Tested

### 1. POST /api_dashboard/inbound/
**Send user message**
```json
{
  "channel": "web",
  "user_id": "test_user_123",
  "session_id": "web:test_user_123",
  "message": {
    "type": "text",
    "text": "Hello",
    "attachments": []
  },
  "timestamp": 1731234567000,
  "raw": { "source": "test-standalone" }
}
```

### 2. POST /api_dashboard/send/
**Send bot response**
```json
{
  "session_id": "web:test_user_123",
  "text": "Hi there!"
}
```

### 3. GET /api_dashboard/messages/
**Get messages**
```
GET /api_dashboard/messages/?session_id=web:test_user_123
GET /api_dashboard/messages/?session_id=web:test_user_123&since=2025-10-25T08:00:00Z
```

### 4. GET /api_dashboard/conversation/
**Get conversation info**
```
GET /api_dashboard/conversation/?session_id=web:test_user_123
```

## 🐛 Troubleshooting

### "Connection failed: 401 Unauthorized"
- **Problem**: Invalid or missing API token
- **Solution**: Check your Bearer token in the configuration

### "Missing required fields"
- **Problem**: Dashboard URL, API Token, or Session ID is empty
- **Solution**: Fill in all required fields

### "Failed to send message"
- **Problem**: Backend error
- **Solution**: Check Django logs for details

### Messages not appearing
- **Problem**: Session ID mismatch or messages not saved
- **Solution**: 
  1. Generate a new session ID
  2. Send a message
  3. Immediately get messages
  4. Check if message appears

## 📝 Testing Checklist

- [ ] Connection test passes
- [ ] Can send user messages
- [ ] Can send bot responses
- [ ] Can retrieve all messages
- [ ] Can filter messages by timestamp
- [ ] Message IDs are unique
- [ ] Bot responses have message_id
- [ ] Same content with different IDs displays both
- [ ] Actual duplicates are filtered
- [ ] Conversation info retrieves correctly

## 🎯 Expected Behavior After Fix

### Scenario 1: Send Message → Get Messages
```
1. Send: "hello"
2. Get messages
3. Expected: Message appears with unique ID
```

### Scenario 2: Send Multiple Same Content
```
1. Send: "ok"
2. Send: "ok"
3. Get messages
4. Expected: Two messages with different IDs
```

### Scenario 3: Bot Response
```
1. Send user message
2. Send bot response
3. Get messages
4. Expected: Both appear, bot response has message_id
```

## 💡 Tips

1. **Use "Generate New Session ID"** to test multiple conversations
2. **Copy message IDs** for debugging specific messages
3. **Check timestamps** to understand message ordering
4. **Monitor logs** for detailed error messages
5. **Test with different message content** to verify deduplication

## 🔗 Related Files

- `HASH_COLLISION_FIX.md` - Technical details of the fix
- `CRITICAL_FIX_EXPLANATION.md` - Root cause analysis
- `core/views.py` - Backend API implementation
- `core/models.py` - Database models

## 📞 Support

If you encounter issues:
1. Check the logs in the test tool
2. Check Django server logs
3. Verify API token is correct
4. Verify session ID format
5. Check database for messages

