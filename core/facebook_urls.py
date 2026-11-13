"""
URL Configuration for Facebook Integration
"""
from django.urls import path
from core import facebook_views, facebook_api

app_name = 'facebook'

urlpatterns = [
    # Messages View - Đặt trước để tránh conflict với API URLs
    path('messages/', facebook_views.facebook_messages, name='facebook_messages'),
    # Pages Management - Trang quản lý Facebook Pages
    path('pages/', facebook_views.facebook_pages_manage, name='facebook_pages_manage'),
    path('pages/<str:page_id>/bot-mode/', facebook_views.facebook_page_bot_mode, name='page_bot_mode'),
    path('pages/<str:page_id>/bot-toggle/', facebook_views.facebook_page_bot_toggle, name='page_bot_toggle'),
    path('pages/<str:page_id>/review-toggle/', facebook_views.facebook_page_review_toggle, name='page_review_toggle'),
    path('pages/schedule/', facebook_views.facebook_workspace_schedule_update, name='workspace_schedule_update'),
    path('pages/<str:page_id>/schedule/', facebook_views.facebook_page_schedule_update, name='page_schedule_update'),
    # Page conversations - Đặt trước API URLs để tránh conflict
    path('pages/<str:page_id>/conversations/', facebook_views.facebook_page_conversations, name='facebook_page_conversations'),
    
    # OAuth URLs
    path('oauth/apps/', facebook_views.facebook_oauth_list_apps, name='oauth_list_apps'),
    path('oauth/connect/', facebook_views.facebook_oauth_connect, name='oauth_connect'),
    path('oauth/start/', facebook_views.facebook_oauth_start, name='oauth_start'),
    path('oauth/callback/', facebook_views.facebook_oauth_callback, name='oauth_callback'),
    path('data-deletion/', facebook_views.facebook_data_deletion_callback, name='data_deletion_callback'),
    path('data-deletion/status/<str:confirmation_code>/', facebook_views.facebook_data_deletion_status, name='data_deletion_status'),
    
    # Webhook URLs
    path('webhook/', facebook_views.facebook_webhook, name='webhook'),
    path('webhook/<str:page_id>/', facebook_views.facebook_webhook, name='webhook_page'),
    path('webhook/debug/', facebook_views.facebook_webhook_debug, name='webhook_debug'),
    
    # Profile Sync
    path('sync-profiles/', facebook_views.facebook_sync_profiles, name='sync_profiles'),
    path('sync-conversations/', facebook_views.facebook_sync_conversations, name='sync_conversations'),
    
    # API URLs - Đặt sau để tránh conflict với pages/ pattern
    path('api/send/', facebook_api.facebook_send_message, name='api_send'),
    path('api/pages/', facebook_api.facebook_list_pages, name='api_list_pages'),
    path('api/pages/<str:page_id>/refresh/', facebook_api.facebook_refresh_token, name='api_refresh_token'),
    path('api/pages/<str:page_id>/sync/', facebook_api.facebook_sync_page_info, name='api_sync_page'),
]




