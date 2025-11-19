from django.urls import path
from django.views.generic import RedirectView
from . import views

app_name = 'users'

urlpatterns = [
    # Redirect root to explicit /login/ path for clarity
    path('', RedirectView.as_view(pattern_name='users:login', permanent=False)),
    path('login/', views.login_page, name='login'),
    path('ajax-login/', views.ajax_login, name='ajax_login'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('system-admin/dashboard/', views.dashboard, name='system_admin_dashboard'),
    path('logout/', views.logout_view, name='logout'),
]
