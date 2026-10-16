"""
URL configuration for chatdash project.
"""
from django.contrib import admin
from django.urls import path, include, re_path
from django.conf import settings
from django.contrib.staticfiles.urls import staticfiles_urlpatterns
from django.views.generic import RedirectView
from django.contrib.sitemaps.views import sitemap
from core import views as core_views
from core import seo as core_seo

urlpatterns = [
    re_path(r'^/+kpi-dashboard/$', RedirectView.as_view(url='/kpi-dashboard/', permanent=False)),
    path('admin/', admin.site.urls),
    # SEO surface - public routes only (see core/seo.py)
    path('robots.txt', core_seo.robots_txt, name='robots_txt'),
    path(
        'sitemap.xml',
        sitemap,
        {'sitemaps': core_seo.SITEMAPS},
        name='django.contrib.sitemaps.views.sitemap',
    ),
    # Trình duyệt và crawler vẫn gọi thẳng /favicon.ico dù trang đã khai <link rel="icon">.
    path(
        'favicon.ico',
        RedirectView.as_view(url=settings.STATIC_URL + 'svg/logochatbot-Kittl.svg', permanent=True),
    ),
    path('terms/', core_views.terms_of_service, name='terms_of_service_public'),
    path('privacy-policy/', core_views.privacy_policy, name='privacy_policy_public'),
    path('privacy/', core_views.privacy_policy, name='privacy_policy_short_public'),
    path('data-deletion/', core_views.data_deletion_instructions, name='data_deletion_instructions_public'),
    path('', include('core.urls')),
    path('zalo/', include('core.zalo_urls')),
    path('facebook/', include('core.facebook_urls')),
    path('', include('core.admin_urls')),  # Admin Console
]

# Serve static files
from django.views.static import serve

if settings.DEBUG:
    urlpatterns += staticfiles_urlpatterns()
    # Serve media files in development
    urlpatterns += [
        re_path(r'^media/(?P<path>.*)$', serve, {'document_root': str(settings.MEDIA_ROOT)}),
    ]
