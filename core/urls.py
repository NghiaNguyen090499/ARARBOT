"""
URL routing for core app
"""
from django.urls import path
from . import views
from . import customer_views
from . import flowise_log_views
from . import flowise_intent_views
from . import sales_views
from . import sales_api_views

urlpatterns = [
    # Authentication
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('healthz/', views.healthz, name='healthz'),
    path('readyz/', views.readyz, name='readyz'),
    # Page views
    path('solution/', views.solution_landing, name='solution_landing'),
    path('', views.dashboard, name='dashboard'),
    path('statistics/', views.statistics, name='statistics'),
    path('kpi-dashboard/', views.kpi_dashboard, name='kpi_dashboard'),
    path('export/', views.export_conversations, name='export_conversations'),
    path('export-session/', views.export_conversations_by_session, name='export_conversations_by_session'),
    path('template-message/', views.template_message, name='template_message'),
    path('c/<str:session_id>', views.conversation_detail, name='conversation_detail'),
    path('customer/<uuid:customer_id>/', customer_views.customer_detail, name='customer_detail'),
    path('customers/', customer_views.customer_list, name='customer_list'),
    # Flowise Logs
    path('flowise-logs/', flowise_log_views.flowise_logs_list, name='flowise_logs'),
    path('flowise-logs/<uuid:log_id>/', flowise_log_views.flowise_log_detail, name='flowise_log_detail'),
    path('flowise-logs/<uuid:log_id>/replay/', flowise_log_views.flowise_log_replay, name='flowise_log_replay'),
    # Flowise Intent Records
    path('flowise-intents/', flowise_intent_views.flowise_intents_list, name='flowise_intents'),
    path('flowise-intents/<uuid:record_id>/', flowise_intent_views.flowise_intent_detail, name='flowise_intent_detail'),
    # REST API endpoints
    path('api_dashboard/', views.api_info, name='api_info'),
    path('api_dashboard/inbound/', views.api_inbound, name='api_inbound'),
    path('api_dashboard/send/', views.api_send, name='api_send'),
    path('api_dashboard/mode/', views.api_mode, name='api_mode'),
    path('api_dashboard/conversations/', views.api_conversations, name='api_conversations'),
    path('api_dashboard/customers/', views.api_customers, name='api_customers'),
    path('api_dashboard/messages/', views.api_messages, name='api_messages'),
    path('api_dashboard/messages/sse/', views.api_messages_sse, name='api_messages_sse'),
    path('api_dashboard/conversation/', views.api_conversation, name='api_conversation'),
    path('api_dashboard/token-status/', views.api_token_status, name='api_token_status'),
    path('api_dashboard/session-candidates/', views.api_session_candidates, name='api_session_candidates'),
    # Flowise Logs API
    path('api_dashboard/flowise-logs/', flowise_log_views.api_flowise_logs, name='api_flowise_logs'),
    path('api_dashboard/flowise-logs/<uuid:log_id>/', flowise_log_views.api_flowise_log_detail, name='api_flowise_log_detail'),
    # Labels API
    path('api_dashboard/labels/', views.api_labels_list, name='api_labels_list'),
    path('api_dashboard/conversation/labels/', views.api_conversation_labels, name='api_conversation_labels'),
    path('api_dashboard/conversation/label/add/', views.api_conversation_label_add, name='api_conversation_label_add'),
    path('api_dashboard/conversation/label/remove/', views.api_conversation_label_remove, name='api_conversation_label_remove'),
    path('chat-test-demo/', views.chat_test_demo, name='chat_test_demo'),
    path('test-api-simple/', views.test_api_simple, name='test_api_simple'),
    path('chat-test-demo-product/', views.chat_test_demo_product, name='chat_test_demo_product'),
    path('chat-test-demo-sse/', views.chat_test_demo_sse, name='chat_test_demo_sse'),
    path('dashboard-test-standalone/', views.dashboard_test_standalone, name='dashboard_test_standalone'),
    # Bot Settings
    path('settings/', views.bot_settings, name='bot_settings'),
    path('api_dashboard/bot/save-prompt/', views.api_bot_save_prompt, name='api_bot_save_prompt'),
    path('api_dashboard/bot/upload-document/', views.api_bot_upload_document, name='api_bot_upload_document'),
    path('api_dashboard/bot/delete-document/<uuid:document_id>/', views.api_bot_delete_document, name='api_bot_delete_document'),
    # Flowise Webhook
    path('flowise/webhook/', views.flowise_webhook, name='flowise_webhook'),
    path('flowise/receive-posts/', views.ReceiveFlowiseWebhook, name='receive_flowise_webhook'),
    path('api_dashboard/product-names/', views.api_product_names, name='api_product_names'),
    # Sales Dashboard
    path('sales/', sales_views.sales_dashboard, name='sales_dashboard'),
    path('sales/customer/<uuid:customer_id>/', sales_views.sales_customer_detail, name='sales_customer_detail'),
    path('sales/lead/<uuid:lead_id>/', sales_views.sales_lead_detail, name='sales_lead_detail'),
    path('sales/export-csv/', sales_views.sales_export_csv, name='sales_export_csv'),
    path('sales/import-csv/', sales_views.sales_import_csv, name='sales_import_csv'),
    path('sales/sync-gsheet/', sales_views.sales_sync_gsheet, name='sales_sync_gsheet'),
    path('sales/sync-gsheet/status/', sales_views.sales_sync_gsheet_status, name='sales_sync_gsheet_status'),
    path('sales/sync-gsheet/master/', sales_views.sales_sync_gsheet_master, name='sales_sync_gsheet_master'),
    path('sales/sync-gsheet/daily/', sales_views.sales_sync_gsheet_daily, name='sales_sync_gsheet_daily'),
    path('sales/sync-gsheet/daily/status/', sales_views.sales_sync_gsheet_daily_status, name='sales_sync_gsheet_daily_status'),
    # Sales API
    path('api_dashboard/sales/lead/<uuid:lead_id>/status/', sales_api_views.api_lead_change_status, name='api_lead_change_status'),
    path('api_dashboard/sales/lead/<uuid:lead_id>/activity/', sales_api_views.api_lead_add_activity, name='api_lead_add_activity'),
    path('api_dashboard/sales/lead/<uuid:lead_id>/follow-up/', sales_api_views.api_lead_set_followup, name='api_lead_set_followup'),
    path('api_dashboard/sales/customer/<uuid:customer_id>/lead/', sales_api_views.api_customer_create_lead, name='api_customer_create_lead'),
    path('api_dashboard/sales/customer/<uuid:customer_id>/update/', sales_api_views.api_customer_update, name='api_customer_update'),
    path('api_dashboard/sales/kpi/', sales_api_views.api_sales_kpi, name='api_sales_kpi'),
    # Sales Export
    path('sales/export/customers/', sales_api_views.export_sales_customers_csv, name='export_sales_customers'),
    path('sales/export/leads/', sales_api_views.export_sales_leads_csv, name='export_sales_leads'),
    # Sales Config Search & Link
    path('api_dashboard/sales/config-search/', sales_api_views.api_config_search, name='api_config_search'),
    path('api_dashboard/sales/interest/<uuid:interest_id>/link-config/', sales_api_views.api_interest_link_config, name='api_interest_link_config'),
    path('api_dashboard/sales/product/<uuid:product_id>/specs/', sales_api_views.api_product_specs, name='api_product_specs'),
    # Product search & Create interest from text
    path('api_dashboard/sales/product-search/', sales_api_views.api_product_search, name='api_product_search'),
    path('api_dashboard/sales/customer/<uuid:customer_id>/create-interest/', sales_api_views.api_create_interest_from_text, name='api_create_interest_from_text'),
    path('api_dashboard/sales/customer/<uuid:customer_id>/auto-link-configs/', sales_api_views.api_auto_link_configs, name='api_auto_link_configs'),
    # Reference prices
    path('api_dashboard/sales/reference-prices/', sales_api_views.api_reference_price_search, name='api_reference_price_search'),
    path('api_dashboard/sales/customer/<uuid:customer_id>/price-suggest/', sales_api_views.api_reference_price_suggest, name='api_reference_price_suggest'),
]
