from django.urls import path
from django.views.generic import RedirectView
from . import views
from loans import views as loan_views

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
    path('verify-email-change/<str:token>/', views.verify_email_change, name='verify_email_change'),
    path('clear-pending-email-change/', views.clear_pending_email_change, name='clear_pending_email_change'),
    path('initiate-email-change/', views.initiate_email_change, name='initiate_email_change'),
    path('verify-email-change-code/', views.verify_email_change_code, name='verify_email_change_code'),
    path('resend-email-change-code/', views.resend_email_change_code, name='resend_email_change_code'),
    path('ajax-verify-email-change-code/', views.ajax_verify_email_change_code, name='verify_email_change_code'),
    path('ajax-resend-email-change-code/', views.ajax_resend_email_change_code, name='resend_email_change_code'),
    path('ajax-login/', views.ajax_login, name='ajax_login'),
    path('forgot-password/', views.forgot_password_page, name='forgot_password'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('system-admin/dashboard/', views.dashboard, name='system_admin_dashboard'),
    path('system-admin/loans/', views.assigned_loans, name='assigned_loans'),
    path('system-admin/loans/<int:loan_id>/', views.loan_details_admin, name='loan_details_admin'),
    path('api/admin/dashboard-stats/', views.admin_dashboard_api, name='admin_dashboard_api'),
    path('my-loans/', loan_views.my_loans, name='my_loans'),
    path('my-loans/apply-loan/', loan_views.apply_loan, name='apply_loan'),
    path('my-loans/loan-details/<int:loan_id>/', loan_views.loan_details, name='loan_details'),
    path('my-loans/unsubmit/<int:loan_id>/', loan_views.delete_pending_loan, name='delete_pending_loan'),
    path('loans/<int:loan_id>/download/<str:document_type>/', loan_views.download_document, name='loan_download_document'),
    path('loan-calculator/', loan_views.loan_calculator, name='loan_calculator'),
    path('api/calculate-loan/', loan_views.api_calculate_loan, name='api_calculate_loan'),
    path('api/get-durations/', loan_views.api_get_durations, name='api_get_durations'),
    path('personal-details/', views.personal_details, name='personal_detail'),
    path('settings/', views.account_settings, name='account_settings'),
    path('2fa-verify/', views.two_factor_verify, name='two_factor_verify'),
    path('resend-2fa/', views.resend_2fa, name='resend_2fa'),
    path('document/<uuid:document_id>/download/', views.download_document, name='download_document'),
    path('document/<uuid:document_id>/preview/', views.preview_document, name='preview_document'),
    path('logout/', views.logout_view, name='logout'),
]
