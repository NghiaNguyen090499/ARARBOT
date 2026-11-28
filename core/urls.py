"""
URL routing for core app
"""
from django.conf import settings
from django.urls import path
from django.views.generic import RedirectView
from . import views
from . import customer_views
from . import google_auth_views
from . import onboarding_views
from . import flowise_log_views
from . import flowise_intent_views
from . import sales_views
from . import sales_api_views
from . import intent_studio_views
from . import automation_views
from . import bot_config_views
from . import knowledge_views
from . import chat_extras_views
from . import draft_views
from . import followup_views
from . import fanpage_views
from . import article_admin_views
from . import content_ai_views
from . import marketing_views
from django.views.decorators.csrf import csrf_exempt
from . import report_views
from . import lead_capture
from . import workspace_views

urlpatterns = [
    # Authentication
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('auth/google/start/', google_auth_views.google_login_start, name='google_login_start'),
    path('auth/google/callback/', google_auth_views.google_login_callback, name='google_login_callback'),
    path('terms/', views.terms_of_service, name='terms_of_service'),
    path('privacy-policy/', views.privacy_policy, name='privacy_policy'),
    path('privacy/', views.privacy_policy, name='privacy_policy_short'),
    path('data-deletion/', views.data_deletion_instructions, name='data_deletion_instructions'),
    path('healthz/', views.healthz, name='healthz'),
    path('readyz/', views.readyz, name='readyz'),
    # Page views
    path('bat-dau/', onboarding_views.onboarding_hub, name='onboarding_hub'),
    path('bat-dau/bo-qua/', onboarding_views.onboarding_dismiss, name='onboarding_dismiss'),
    path('api_dashboard/onboarding/tested/', onboarding_views.onboarding_mark_tested, name='onboarding_mark_tested'),
    # `/` là trang giới thiệu chính thức; /solution/ giữ lại dạng 301 để link
    # cũ, QR và quảng cáo đã in vẫn dùng được và dồn authority về domain gốc.
    path('solution/', RedirectView.as_view(pattern_name='home', permanent=True), name='solution_landing'),
    # Trang đích theo lĩnh vực: slug tiếng Việt không dấu, sinh từ nhãn pack
    # trong core/industry_packs/ (xem core.industry_pages.vi_slug).
    path('giai-phap/', views.industry_index, name='industry_index'),
    path('giai-phap/<slug:slug>/', views.industry_landing, name='industry_landing'),
    path('', views.dashboard, name='home'),
    path('overview/', views.operations_overview, name='operations_overview'),
    path('queue/', views.operations_queue, name='operations_queue'),
    # Báo cáo gửi ra ngoài: không cần đăng nhập nhưng bị chặn index. Phải khai
    # trước route bắt slug công ty trong core/admin_urls.py, nếu không
    # `bao_cao_2026_0907` sẽ bị hiểu là slug của một workspace. Khai cả bản có
    # và không có dấu gạch chéo cuối để link đã gửi đi không bị redirect.
    path('bao_cao_2026_0907_don_gian', report_views.bao_cao_2026_0907_don_gian, name='bao_cao_2026_0907_don_gian'),
    path('bao_cao_2026_0907_don_gian/', report_views.bao_cao_2026_0907_don_gian, name='bao_cao_2026_0907_don_gian_slash'),
    path('bao_cao_2026_0907', report_views.bao_cao_2026_0907, name='bao_cao_2026_0907'),
    path('bao_cao_2026_0907/', report_views.bao_cao_2026_0907, name='bao_cao_2026_0907_slash'),
    # Duyệt tin: AI soạn sẵn, người bấm mới gửi cho khách
    path('duyet-tin/', draft_views.draft_review, name='draft_review'),
    path('nhac-lai/', followup_views.followup_page, name='followup_page'),
    path('api_dashboard/followups/', followup_views.api_followup_list, name='api_followup_list'),
    path('api_dashboard/followups/<uuid:follow_up_id>/send/', followup_views.api_followup_send, name='api_followup_send'),
    path('api_dashboard/followups/<uuid:follow_up_id>/skip/', followup_views.api_followup_skip, name='api_followup_skip'),
    path('api_dashboard/followups/settings/<str:page_id>/', followup_views.api_followup_settings, name='api_followup_settings'),
    path('api_dashboard/followups/template-preview/', followup_views.api_followup_template_preview, name='api_followup_template_preview'),
    path('api_dashboard/followups/thread/', followup_views.api_followup_thread, name='api_followup_thread'),
    path('api_dashboard/followups/dry-run/', followup_views.api_followup_dry_run, name='api_followup_dry_run'),
    path('api_dashboard/conversations/<str:session_id>/followup/', followup_views.api_conversation_followup, name='api_conversation_followup'),
    path('fanpage/', fanpage_views.fanpage_page, name='fanpage'),
    path('fanpage/hanh-dong/', fanpage_views.fanpage_action, name='fanpage_action'),
    path('bai-viet/', article_admin_views.article_list, name='article_list'),
    path('bai-viet/moi/', article_admin_views.article_new, name='article_new'),
    path('bai-viet/kiem-tra/', article_admin_views.article_check_api, name='article_check_api'),
    path('bai-viet/anh/', article_admin_views.article_image_upload, name='article_image_upload'),
    path('bai-viet/ai/', content_ai_views.ai_start, name='content_ai_start'),
    path('bai-viet/ai/<int:pk>/', content_ai_views.ai_status, name='content_ai_status'),
    path('bai-viet/chu-de/', content_ai_views.topic_action, name='content_topic_action'),
    path('bai-viet/<int:pk>/', article_admin_views.article_edit, name='article_edit'),
    path('bai-viet/<int:pk>/xem-truoc/', article_admin_views.article_preview, name='article_preview'),
    path('api_dashboard/drafts/', draft_views.api_draft_list, name='api_draft_list'),
    path('api_dashboard/drafts/stats/', draft_views.api_draft_stats, name='api_draft_stats'),
    path('api_dashboard/drafts/<uuid:draft_id>/', draft_views.api_draft_detail, name='api_draft_detail'),
    path('api_dashboard/drafts/<uuid:draft_id>/approve/', draft_views.api_draft_approve, name='api_draft_approve'),
    path('api_dashboard/drafts/<uuid:draft_id>/reject/', draft_views.api_draft_reject, name='api_draft_reject'),
    path('bot-ai/', bot_config_views.bot_ai_hub, name='bot_ai_hub'),
    path('knowledge/', knowledge_views.knowledge_hub, name='knowledge_hub'),
    path('automations/', automation_views.automation_hub, name='automation_hub'),
    path('team/', views.team_hub, name='team_hub'),
    path('audit-log/', views.audit_log_hub, name='audit_log_hub'),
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
    path('flowise-logs/export/', flowise_log_views.flowise_logs_export, name='flowise_logs_export'),
    path('flowise-logs/<uuid:log_id>/', flowise_log_views.flowise_log_detail, name='flowise_log_detail'),
    path('flowise-logs/<uuid:log_id>/replay/', flowise_log_views.flowise_log_replay, name='flowise_log_replay'),
    # Flowise Intent Records
    path('flowise-intents/', flowise_intent_views.flowise_intents_list, name='flowise_intents'),
    path('flowise-intents/export/', flowise_intent_views.flowise_intents_export, name='flowise_intents_export'),
    path('flowise-intents/<uuid:record_id>/', flowise_intent_views.flowise_intent_detail, name='flowise_intent_detail'),
    path('api_dashboard/intent-records/bulk-review/', flowise_intent_views.api_bulk_review, name='api_intent_bulk_review'),
    path('api_dashboard/intent-records/promote/', flowise_intent_views.api_promote_to_example, name='api_intent_promote_example'),
    # Intent Studio
    path('intent-studio/', intent_studio_views.intent_studio, name='intent_studio'),
    path('api_dashboard/intents/apply-pack/', intent_studio_views.api_apply_pack, name='api_intent_apply_pack'),
    path('api_dashboard/intents/generate/', intent_studio_views.api_generate, name='api_intent_generate'),
    path('api_dashboard/intents/save/', intent_studio_views.api_save, name='api_intent_save'),
    path('api_dashboard/intents/test/', intent_studio_views.api_test, name='api_intent_test'),
    path('api_dashboard/intents/publish/', intent_studio_views.api_publish, name='api_intent_publish'),
    path('api_dashboard/intents/runtime/', intent_studio_views.api_runtime, name='api_intent_runtime'),
    path('api_dashboard/intents/create/', intent_studio_views.api_intent_upsert, name='api_intent_create'),
    path('api_dashboard/intents/<uuid:intent_id>/update/', intent_studio_views.api_intent_upsert, name='api_intent_update'),
    path('api_dashboard/intents/<uuid:intent_id>/toggle/', intent_studio_views.api_intent_toggle, name='api_intent_toggle'),
    path('api_dashboard/intents/<uuid:intent_id>/delete/', intent_studio_views.api_intent_delete, name='api_intent_delete'),
    path('api_dashboard/intents/<uuid:intent_id>/examples/', intent_studio_views.api_intent_examples, name='api_intent_examples'),
    path('api_dashboard/intents/versions/', intent_studio_views.api_versions, name='api_intent_versions'),
    path('api_dashboard/intents/rollback/', intent_studio_views.api_rollback, name='api_intent_rollback'),
    # REST API endpoints
    # Nhận yêu cầu tư vấn từ trang public
    path('lien-he/', lead_capture.submit_lead, name='submit_lead'),
    path('lien-he/bam/', csrf_exempt(lead_capture.record_contact_click), name='contact_click'),
    path('marketing/', marketing_views.marketing_dashboard, name='marketing_dashboard'),
    path('marketing/lead/', marketing_views.lead_update, name='marketing_lead_update'),
    # Bài hướng dẫn — trục nội dung bắt truy vấn dài
    path('huong-dan/', views.article_index, name='article_index'),
    path('huong-dan/<slug:slug>/', views.article_detail, name='article_detail'),
    path('api_dashboard/', views.api_info, name='api_info'),
    path('api_dashboard/inbound/', views.api_inbound, name='api_inbound'),
    path('api_dashboard/send/', views.api_send, name='api_send'),
    path('api_dashboard/send-attachment/', chat_extras_views.api_send_attachment, name='api_send_attachment'),
    # Ảnh nhân viên gửi — Facebook/Zalo tải file này ẩn danh nên route công khai
    path('uploads/agent/<str:filename>', chat_extras_views.serve_agent_upload, name='agent_upload_file'),
    path('api_dashboard/mode/', views.api_mode, name='api_mode'),
    # Câu trả lời nhanh cho khung chat nhân viên
    path('api_dashboard/canned/', chat_extras_views.api_canned_list, name='api_canned_list'),
    path('api_dashboard/canned/save/', chat_extras_views.api_canned_save, name='api_canned_save'),
    path('api_dashboard/canned/delete/', chat_extras_views.api_canned_delete, name='api_canned_delete'),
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
    # Bot Settings
    path('settings/', bot_config_views.bot_settings, name='bot_settings'),
    path('api_dashboard/bot/list/', bot_config_views.api_bot_list, name='api_bot_list'),
    path('api_dashboard/bot/create/', bot_config_views.api_bot_create, name='api_bot_create'),
    path('api_dashboard/bot/<uuid:bot_id>/update/', bot_config_views.api_bot_update, name='api_bot_update'),
    path('api_dashboard/bot/<uuid:bot_id>/delete/', bot_config_views.api_bot_delete, name='api_bot_delete'),
    path('api_dashboard/bot/<uuid:bot_id>/preview/', bot_config_views.api_bot_preview, name='api_bot_preview'),
    # Kho tri thức
    path('knowledge/export/', knowledge_views.knowledge_export_csv, name='knowledge_export'),
    path('api_dashboard/knowledge/create/', knowledge_views.api_knowledge_create, name='api_knowledge_create'),
    path('api_dashboard/knowledge/search/', knowledge_views.api_knowledge_search, name='api_knowledge_search'),
    path('api_dashboard/knowledge/<uuid:document_id>/', knowledge_views.api_knowledge_detail, name='api_knowledge_detail'),
    path('api_dashboard/knowledge/<uuid:document_id>/update/', knowledge_views.api_knowledge_update, name='api_knowledge_update'),
    path('api_dashboard/knowledge/<uuid:document_id>/reprocess/', knowledge_views.api_knowledge_reprocess, name='api_knowledge_reprocess'),
    path('api_dashboard/knowledge/<uuid:document_id>/delete/', knowledge_views.api_knowledge_delete, name='api_knowledge_delete'),
    # Automation
    path('api_dashboard/automation/rules/create/', automation_views.api_rule_save, name='api_rule_create'),
    path('api_dashboard/automation/rules/<uuid:rule_id>/update/', automation_views.api_rule_save, name='api_rule_update'),
    path('api_dashboard/automation/rules/<uuid:rule_id>/toggle/', automation_views.api_rule_toggle, name='api_rule_toggle'),
    path('api_dashboard/automation/rules/<uuid:rule_id>/delete/', automation_views.api_rule_delete, name='api_rule_delete'),
    path('api_dashboard/automation/playbook/', automation_views.api_rule_apply_playbook, name='api_rule_playbook'),
    path('api_dashboard/automation/simulate/', automation_views.api_rule_simulate, name='api_rule_simulate'),
    path('api_dashboard/automation/runs/', automation_views.api_rule_runs, name='api_rule_runs'),
    path('api_dashboard/automation/labels/', automation_views.api_label_options, name='api_label_options'),
    path('api_dashboard/automation/labels/create/', automation_views.api_label_save, name='api_label_create'),
    path('api_dashboard/automation/labels/<int:label_id>/update/', automation_views.api_label_save, name='api_label_update'),
    path('api_dashboard/automation/labels/<int:label_id>/delete/', automation_views.api_label_delete, name='api_label_delete'),
    # Workspace scope
    path('workspace/switch/', workspace_views.workspace_switch, name='workspace_switch'),
    # Flowise Webhook
    path('flowise/webhook/', views.flowise_webhook, name='flowise_webhook'),
    path('flowise/receive-posts/', views.ReceiveFlowiseWebhook, name='receive_flowise_webhook'),
    path('api_dashboard/product-names/', views.api_product_names, name='api_product_names'),
    # Sales Dashboard
    path('sales/', sales_views.sales_dashboard, name='sales_dashboard'),
    path('sales/report/', sales_views.sales_report, name='sales_report'),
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

if settings.DEBUG:
    urlpatterns += [
        path('intent-studio-demo/', views.intent_studio_demo, name='intent_studio_demo'),
    ]
