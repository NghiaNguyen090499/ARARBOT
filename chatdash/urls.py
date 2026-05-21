"""
URL configuration for chatdash project.
"""
from django.contrib import admin
from django.urls import path, include, re_path
from django.conf import settings
from django.conf.urls.static import static
from django.views.generic import RedirectView

urlpatterns = [
    re_path(r'^/+kpi-dashboard/$', RedirectView.as_view(url='/kpi-dashboard/', permanent=False)),
    path('admin/', admin.site.urls),
    path('', include('core.urls')),
    path('zalo/', include('core.zalo_urls')),
    path('facebook/', include('core.facebook_urls')),
    path('', include('core.admin_urls')),  # Admin Console
]

# Serve static files
from django.views.static import serve

if settings.DEBUG:
    # Development: Serve from STATICFILES_DIRS (core/static)
    for static_dir in settings.STATICFILES_DIRS:
        urlpatterns += [
            re_path(r'^static/(?P<path>.*)$', serve, {'document_root': str(static_dir)}),
        ]
    # Serve media files in development
    urlpatterns += [
        re_path(r'^media/(?P<path>.*)$', serve, {'document_root': str(settings.MEDIA_ROOT)}),
    ]
