"""
WebSocket routing configuration
"""
from django.urls import re_path
from . import consumers

websocket_urlpatterns = [
    re_path(
        r'ws/conversation/(?P<session_id>[^/]+)/$',
        consumers.ConversationConsumer.as_asgi()
    ),
    re_path(
        r'ws/dashboard/$',
        consumers.DashboardConsumer.as_asgi()
    ),
]

