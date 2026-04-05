# Custom error handlers for production
handler404 = 'users.views.handler404'
handler500 = 'users.views.handler500'
"""
URL configuration for clemmoh_loans project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from django.http import JsonResponse
from payments import views as payments_views
from loans.admin import penalty_scheduler_api, penalty_logs_api


def health_check(request):
    """Health check endpoint for deployment verification"""
    from django.db import connection
    try:
        # Check database connectivity
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        return JsonResponse({
            'status': 'healthy',
            'timestamp': __import__('datetime').datetime.now().isoformat()
        })
    except Exception as e:
        return JsonResponse({
            'status': 'unhealthy',
            'error': str(e)
        }, status=503)

urlpatterns = [
    path('health/', health_check),
    path('admin/penalty-processing/', include('loans.admin_urls')),
    path('admin/', admin.site.urls),
    path('', include('users.urls')),
    path('', include('loans.url')),
    path('messaging/', include('messaging.urls')),
    path('notifications/', include('notifications.url')),
    path('payments/', include('payments.url')),
    # Ensure admin API proxies resolve even if users' proxy routes are bypassed
    path('system-admin/api/verify-payment/', payments_views.api_verify_payment),
    path('system-admin/api/mark-payment-verified/', payments_views.api_mark_payment_verified),
    path('system-admin/api/penalty-scheduler/', penalty_scheduler_api),
    path('system-admin/api/penalty-logs/', penalty_logs_api),
]


# Serve static files in production for local testing (not for real production use)
from django.conf import settings
from django.conf.urls.static import static
if not settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
else:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATICFILES_DIRS[0])
