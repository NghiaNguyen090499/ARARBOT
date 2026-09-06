"""WebSocket consumers for real-time chat updates."""

import asyncio
import json
import logging
import re
from datetime import datetime, timezone

from django.conf import settings
from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer

from .models import Conversation, Message
from .utils import exclude_hidden_duplicate_messages, filter_redundant_facebook_outbound_messages

logger = logging.getLogger(__name__)
MAX_WS_MESSAGE_BYTES = int(getattr(settings, "WS_MAX_MESSAGE_BYTES", 16 * 1024))
WS_IDLE_TIMEOUT_SECONDS = int(getattr(settings, "WS_IDLE_TIMEOUT_SECONDS", 120))
WS_PING_INTERVAL_SECONDS = int(getattr(settings, "WS_PING_INTERVAL_SECONDS", 25))
WS_MAX_CONNECTIONS_PER_PROCESS = int(getattr(settings, "WS_MAX_CONNECTIONS_PER_PROCESS", 4000))

# Basic in-memory metrics (reset on process restart)
active_dashboard_connections = 0
active_conversation_connections = 0

# Giới hạn 80 ký tự: tên channel group của Channels tối đa 100 ký tự và
# đã mất 13 ký tự cho tiền tố "conversation_".
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9:_.\-]{1,80}$")


def conversation_group_name(session_id):
    """Tên channel group của một hội thoại (ký tự group bị Channels giới hạn)."""
    safe_session_id = session_id.replace(":", "_").replace("/", "_").replace(" ", "_")
    return f"conversation_{safe_session_id}"


def build_typing_payload(data, user, session_id):
    """Chuẩn hoá sự kiện "nhân viên đang gõ" trước khi phát cho client khác."""
    display_name = ""
    if user is not None and getattr(user, "is_authenticated", False):
        display_name = getattr(user, "first_name", "") or getattr(user, "username", "") or ""

    return {
        "typing": bool(data.get("typing", True)),
        # client_id để mỗi tab tự bỏ qua sự kiện do chính nó phát ra
        "client_id": str(data.get("client_id", ""))[:64],
        "name": str(display_name)[:40],
        "session_id": session_id,
    }


class DashboardConsumer(AsyncWebsocketConsumer):
    """WebSocket consumer for dashboard real-time updates."""

    async def connect(self):
        global active_dashboard_connections, active_conversation_connections

        # ``disconnect`` is also called when a handshake is rejected before the
        # consumer joins a group. Keep explicit state so those early exits do
        # not access an unset attribute or decrement another live connection.
        self.room_group_name = None
        self._connected = False

        user = self.scope.get("user")
        if not user or not user.is_authenticated:
            await self.close(code=4401)
            return

        total_connections = active_dashboard_connections + active_conversation_connections
        if total_connections >= WS_MAX_CONNECTIONS_PER_PROCESS:
            logger.warning("Rejecting dashboard websocket: max connections reached total=%s", total_connections)
            await self.close(code=1013)
            return

        self.room_group_name = "dashboard_updates"

        await self.channel_layer.group_add(self.room_group_name, self.channel_name)
        await self.accept()

        self._connected = True
        active_dashboard_connections += 1
        logger.info("Dashboard WebSocket connected active=%s", active_dashboard_connections)

        await self.send(
            text_data=json.dumps(
                {
                    "type": "connection",
                    "status": "connected",
                    "message": "Connected to dashboard updates",
                }
            )
        )

    async def disconnect(self, close_code):
        global active_dashboard_connections

        if self.room_group_name:
            await self.channel_layer.group_discard(self.room_group_name, self.channel_name)
        if self._connected:
            active_dashboard_connections = max(0, active_dashboard_connections - 1)
            self._connected = False
        logger.info(
            "Dashboard WebSocket disconnected code=%s active=%s",
            close_code,
            active_dashboard_connections,
        )

    async def receive(self, text_data):
        try:
            if len((text_data or "").encode("utf-8")) > MAX_WS_MESSAGE_BYTES:
                await self.close(code=1009)
                return

            data = json.loads(text_data)
            message_type = data.get("type")

            if message_type == "ping":
                await self.send(
                    text_data=json.dumps(
                        {
                            "type": "pong",
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                        }
                    )
                )
            elif message_type == "agent_typing":
                # Panel chat trong dashboard chỉ mở socket dashboard, nên sự kiện
                # đang gõ được nhận ở đây rồi phát sang group của hội thoại.
                session_id = str(data.get("session_id") or "")
                if not SESSION_ID_RE.match(session_id):
                    logger.warning("Bỏ qua agent_typing với session_id không hợp lệ")
                    return
                payload = build_typing_payload(data, self.scope.get("user"), session_id)
                event = {"type": "agent_typing", "payload": payload}
                await self.channel_layer.group_send(conversation_group_name(session_id), event)
                await self.channel_layer.group_send(self.room_group_name, event)
            else:
                logger.warning("Unknown dashboard message type=%s", message_type)

        except json.JSONDecodeError as err:
            logger.warning("Dashboard JSON decode error=%s", err)
            await self.send(text_data=json.dumps({"type": "error", "error": "Invalid JSON"}))
        except Exception:
            logger.exception("Error in dashboard receive")
            await self.send(text_data=json.dumps({"type": "error", "error": "Server error"}))

    async def new_conversation(self, event):
        await self.send(text_data=json.dumps({"type": "new_conversation", "conversation": event["conversation"]}))

    async def new_message(self, event):
        await self.send(text_data=json.dumps({"type": "new_message", "message": event["message"]}))

    async def conversation_update(self, event):
        await self.send(text_data=json.dumps({"type": "conversation_update", "conversation": event["conversation"]}))

    async def draft_event(self, event):
        """Nháp AI vừa được tạo hoặc vừa được xử lý — cho trang /duyet-tin/."""
        await self.send(text_data=json.dumps({
            "type": "draft_event",
            "event": event.get("event"),
            "draft": event.get("draft"),
        }))

    async def agent_typing(self, event):
        payload = dict(event.get("payload") or {})
        payload["type"] = "agent_typing"
        await self.send(text_data=json.dumps(payload))


class ConversationConsumer(AsyncWebsocketConsumer):
    """WebSocket consumer for conversation-level updates."""

    async def connect(self):
        global active_dashboard_connections, active_conversation_connections

        user = self.scope.get("user")
        if not user or not user.is_authenticated:
            await self.close(code=4401)
            return

        total_connections = active_dashboard_connections + active_conversation_connections
        if total_connections >= WS_MAX_CONNECTIONS_PER_PROCESS:
            logger.warning("Rejecting conversation websocket: max connections reached total=%s", total_connections)
            await self.close(code=1013)
            return

        self.session_id = self.scope["url_route"]["kwargs"]["session_id"]
        if not await self.conversation_exists(self.session_id):
            await self.close(code=4404)
            return

        self.room_group_name = conversation_group_name(self.session_id)
        self.connected_at = datetime.now(timezone.utc)
        self.last_activity = self.connected_at
        self._connected = True
        self._ping_task = None

        await self.channel_layer.group_add(self.room_group_name, self.channel_name)
        await self.accept()

        active_conversation_connections += 1
        logger.info(
            "Conversation WebSocket connected session=%s active=%s",
            self.session_id,
            active_conversation_connections,
        )

        await self.send(
            text_data=json.dumps(
                {
                    "type": "connection",
                    "status": "connected",
                    "session_id": self.session_id,
                    "connected_at": self.connected_at.isoformat(),
                    "message": "Connected to conversation",
                }
            )
        )

        self._ping_task = asyncio.create_task(self.ping_task())

    async def disconnect(self, close_code):
        global active_conversation_connections

        self._connected = False
        if getattr(self, "_ping_task", None) and not self._ping_task.done():
            self._ping_task.cancel()
            try:
                await self._ping_task
            except asyncio.CancelledError:
                pass

        if getattr(self, "room_group_name", None):
            await self.channel_layer.group_discard(self.room_group_name, self.channel_name)
        active_conversation_connections = max(0, active_conversation_connections - 1)
        duration_s = (
            (datetime.now(timezone.utc) - self.connected_at).total_seconds()
            if getattr(self, "connected_at", None)
            else None
        )
        logger.info(
            "Conversation WebSocket disconnected session=%s code=%s active=%s duration_s=%s",
            getattr(self, "session_id", "-"),
            close_code,
            active_conversation_connections,
            duration_s,
        )

    async def receive(self, text_data):
        self.last_activity = datetime.now(timezone.utc)

        try:
            if len((text_data or "").encode("utf-8")) > MAX_WS_MESSAGE_BYTES:
                await self.close(code=1009)
                return

            data = json.loads(text_data)
            message_type = data.get("type")

            if message_type == "ping":
                await self.send(
                    text_data=json.dumps(
                        {
                            "type": "pong",
                            "timestamp": self.last_activity.isoformat(),
                            "session_id": self.session_id,
                        }
                    )
                )
            elif message_type == "pong":
                return
            elif message_type == "new_message":
                message_data = data.get("message", {})
                await self.channel_layer.group_send(
                    self.room_group_name,
                    {
                        "type": "message_update",
                        "message": message_data,
                    },
                )
            elif message_type == "agent_typing":
                # Nhân viên đang gõ: phát cho người khác đang mở cùng hội thoại
                # (và cho dashboard) để tránh hai người trả lời trùng một khách.
                payload = build_typing_payload(data, self.scope.get("user"), self.session_id)
                event = {"type": "agent_typing", "payload": payload}
                await self.channel_layer.group_send(self.room_group_name, event)
                await self.channel_layer.group_send("dashboard_updates", event)
            elif message_type == "subscribe":
                await self.send(
                    text_data=json.dumps(
                        {
                            "type": "subscribed",
                            "session_id": self.session_id,
                            "message": "Subscribed to conversation updates",
                        }
                    )
                )
            elif message_type == "get_recent_messages":
                since = data.get("since")
                recent_messages = await self.get_recent_messages(since)
                await self.send(
                    text_data=json.dumps(
                        {
                            "type": "recent_messages",
                            "messages": recent_messages,
                            "session_id": self.session_id,
                        }
                    )
                )
            else:
                logger.warning("Unknown message type=%s session=%s", message_type, self.session_id)

        except json.JSONDecodeError:
            if self._connected:
                await self.send(text_data=json.dumps({"type": "error", "error": "Invalid JSON"}))
        except Exception:
            logger.exception("Error in conversation receive session=%s", getattr(self, "session_id", "-"))
            if self._connected:
                await self.send(text_data=json.dumps({"type": "error", "error": "Server error"}))

    async def message_update(self, event):
        if not self._connected:
            return
        await self.send(text_data=json.dumps({"type": "message_update", "message": event["message"]}))

    async def agent_typing(self, event):
        if not self._connected:
            return
        payload = dict(event.get("payload") or {})
        payload["type"] = "agent_typing"
        await self.send(text_data=json.dumps(payload))

    async def broadcast_message(self, event):
        if not self._connected:
            return
        await self.send(text_data=json.dumps(event["data"]))

    @database_sync_to_async
    def get_recent_messages(self, since=None):
        try:
            messages_qs = exclude_hidden_duplicate_messages(
                Message.objects.filter(session_id=self.session_id)
            )

            if since:
                try:
                    since_dt = datetime.fromisoformat(since.replace("Z", "+00:00"))
                    messages_qs = messages_qs.filter(ts__gt=since_dt)
                except (ValueError, AttributeError):
                    pass

            messages = list(messages_qs.order_by("ts")[:50])
            messages = filter_redundant_facebook_outbound_messages(messages)
            return [
                {
                    "id": str(msg.id),
                    "session_id": msg.session_id,
                    "direction": msg.direction,
                    "type": msg.type,
                    "text": msg.text,
                    "attachments": msg.attachments,
                    "raw": msg.raw,
                    "ts": msg.ts.isoformat(),
                    "created_at": msg.created_at.isoformat(),
                }
                for msg in messages
            ]
        except Exception:
            logger.exception("Error getting recent messages session=%s", getattr(self, "session_id", "-"))
            return []

    @database_sync_to_async
    def conversation_exists(self, session_id):
        return Conversation.objects.filter(session_id=session_id).exists()

    async def ping_task(self):
        try:
            while self._connected:
                await asyncio.sleep(WS_PING_INTERVAL_SECONDS)
                if not self._connected:
                    break

                time_since_activity = (datetime.now(timezone.utc) - self.last_activity).total_seconds()
                if time_since_activity > WS_IDLE_TIMEOUT_SECONDS:
                    logger.warning(
                        "Closing idle websocket session=%s idle_seconds=%s",
                        self.session_id,
                        int(time_since_activity),
                    )
                    self._connected = False
                    await self.close()
                    break

                await self.send(
                    text_data=json.dumps(
                        {
                            "type": "ping",
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                        }
                    )
                )
        except asyncio.CancelledError:
            pass
        except Exception:
            if self._connected:
                logger.exception("Error in ping task session=%s", getattr(self, "session_id", "-"))
