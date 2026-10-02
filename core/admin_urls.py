"""
Admin Console URLs
"""
from django.urls import path
from . import admin_views

urlpatterns = [
    path('admin-console/', admin_views.admin_dashboard, name='admin_dashboard'),
    path('admin-console/accounts/', admin_views.admin_accounts, name='admin_accounts'),
    path('admin-console/companies/', admin_views.admin_companies, name='admin_companies'),
    path('admin-console/companies/<uuid:company_id>/select/', admin_views.admin_select_workspace, name='admin_select_workspace'),
    path('admin-console/companies/<uuid:company_id>/', admin_views.admin_company_detail, name='admin_company_detail'),
    path('admin-console/connections/', admin_views.admin_all_connections, name='admin_all_connections'),
    # Company dashboard và permissions
    path('<slug:slug>/conversations/', admin_views.company_dashboard_conversations, name='company_dashboard_conversations'),
    path('<slug:slug>/', admin_views.company_dashboard, name='company_dashboard'),
    path('company/<slug:slug>/permissions/', admin_views.company_permissions, name='company_permissions'),
]

