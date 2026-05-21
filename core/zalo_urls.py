"""
URL Configuration for Zalo Integration
"""
from django.urls import path
from core import zalo_views, zalo_api

app_name = 'zalo'

urlpatterns = [
    # Messages View
    path('messages/', zalo_views.zalo_messages, name='zalo_messages'),
    
    # OAuth URLs
    path('oauth/apps/', zalo_views.zalo_oauth_list_apps, name='oauth_list_apps'),
    path('oauth/qr/', zalo_views.zalo_oauth_get_qr, name='oauth_get_qr'),
    path('oauth/connect/', zalo_views.zalo_oauth_connect, name='oauth_connect'),
    path('oauth/start/', zalo_views.zalo_oauth_start, name='oauth_start'),
    path('oauth/callback/', zalo_views.zalo_oauth_callback, name='oauth_callback'),
    
    # Webhook URLs
    path('webhook/', zalo_views.zalo_webhook, name='webhook'),
    path('webhook/<str:oa_id>/', zalo_views.zalo_webhook, name='webhook_oa'),
    
    # Sync URLs
    path('sync-profiles/', zalo_views.zalo_sync_profiles, name='sync_profiles'),
    path('sync-user-list/', zalo_views.zalo_sync_user_list, name='sync_user_list'),
    
    # API URLs
    path('api/send/', zalo_api.zalo_send_message, name='api_send'),
    path('api/oas/', zalo_api.zalo_list_oas, name='api_list_oas'),
    path('api/oas/<str:oa_id>/refresh/', zalo_api.zalo_refresh_token, name='api_refresh_token'),
    path('api/oas/<str:oa_id>/sync/', zalo_api.zalo_sync_oa_info, name='api_sync_oa'),
    path('api/user-profile/', zalo_api.zalo_get_user_profile, name='api_user_profile'),
    path('api/user-list/', zalo_api.zalo_get_user_list, name='api_user_list'),
]

