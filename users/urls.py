from django.urls import path
from django.views.generic import RedirectView
from . import views

app_name = 'users'

urlpatterns = [
    # Site root -> public landing page
    path('', views.landing_page, name='landing'),
    path('blog.html', views.blog_page, name='blog'),
    path('blog-details.html', views.blog_details_page, name='blog_details'),
    path('login/', views.login_page, name='login'),
    path('signup/', views.signup_page, name='signup'),
    path('ajax-signup/', views.ajax_signup, name='ajax_signup'),
    path('ajax-verify-code/', views.ajax_verify_code, name='ajax_verify_code'),
    path('ajax-resend-verification/', views.ajax_resend_verification, name='ajax_resend_verification'),
    path('verify-email/<str:token>/', views.verify_email, name='verify_email'),
    path('ajax-login/', views.ajax_login, name='ajax_login'),
    path('forgot-password/', views.forgot_password_page, name='forgot_password'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('system-admin/dashboard/', views.dashboard, name='system_admin_dashboard'),
    path('logout/', views.logout_view, name='logout'),
]
