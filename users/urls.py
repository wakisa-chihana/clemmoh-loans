from django.urls import path
from django.views.generic import RedirectView
from django.shortcuts import redirect
from django.http import HttpResponse
from . import views
from messaging import views as messaging_views
from notifications import views as notification_views
from payments import views as payments_views

app_name = 'users'

urlpatterns = [
    # Site root -> public landing page
    path('', views.landing_page, name='landing'),
    path('blog.html', views.blog_page, name='blog'),
    path('blog-details.html', views.blog_details_page, name='blog_details'),
    path('login/', views.login_page, name='login'),
    path('lock-screen/', views.lock_screen_view, name='lock_screen'),
    path('lock-session/', views.lock_session_view, name='lock_session'),
    path('signup/', views.signup_page, name='signup'),
    path('ajax-validate-step1/', views.ajax_validate_step1, name='ajax_validate_step1'),
    path('ajax-validate-step2/', views.ajax_validate_step2, name='ajax_validate_step2'),
    path('ajax-validate-step3/', views.ajax_validate_step3, name='ajax_validate_step3'),
    path('email-verification/', views.email_verification_page, name='email_verification'),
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
    path('reset-password/<str:token>/', views.reset_password_page, name='reset_password'),
    path('ajax-reset-password/', views.ajax_reset_password, name='ajax_reset_password'),
    path('reset-password/<str:token>/', views.reset_password_page, name='reset_password'),
    path('ajax-reset-password/', views.ajax_reset_password, name='ajax_reset_password'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('api/admin/dashboard-stats/', views.admin_dashboard_api, name='admin_dashboard_api'),
    path('api/admin/loans-history/', views.admin_loans_history_api, name='admin_loans_history_api'),
    path('api/admin/payments-history/', views.admin_payments_history_api, name='admin_payments_history_api'),
    path('api/admin/history-analytics/', views.admin_history_analytics_api, name='admin_history_analytics_api'),
    path('api/loans-history/', views.user_loans_history_api, name='user_loans_history_api'),
    path('api/payments-history/', views.user_payments_history_api, name='user_payments_history_api'),
    path('api/history-analytics/', views.user_history_analytics_api, name='user_history_analytics_api'),
    path('personal-details/', views.personal_details, name='personal_detail'),
    path('update-profile/', views.update_profile, name='update_profile'),
    path('settings/', views.account_settings, name='account_settings'),
    path('history/', views.user_history, name='user_history'),
    path('messaging/', messaging_views.user_messaging, name='user_messaging'),
    path('2fa-verify/', views.two_factor_verify, name='two_factor_verify'),
    path('resend-2fa/', views.resend_2fa, name='resend_2fa'),
    path('document/<uuid:document_id>/download/', views.download_document, name='download_document'),
    path('document/<uuid:document_id>/preview/', views.preview_document, name='preview_document'),
    path('profile-picture/<uuid:user_id>/', views.profile_picture, name='profile_picture'),
    
    # System Admin URLs (staff/superusers only)
    path('system-admin/dashboard/', views.admin_dashboard, name='system_admin_dashboard'),
    path('system-admin/personal-details/', views.personal_details, name='system_admin_personal_details'),
    path('system-admin/account-settings/', views.account_settings, name='system_admin_account_settings'),
    path('system-admin/history/', views.history, name='system_admin_history'),
    path('system-admin/activity/', views.admin_activity, name='system_admin_activity'),
    path('system-admin/loans/', views.assigned_loans, name='system_admin_loans'),
    path('system-admin/loans/<int:loan_id>/', views.loan_details_admin, name='system_admin_loan_details'),
    path('system-admin/messaging/', messaging_views.admin_messaging, name='system_admin_messaging'),
    path('system-admin/notifications/', notification_views.admin_notifications, name='system_admin_notifications'),
    path('system-admin/payments/', payments_views.admin_payments, name='system_admin_payments'),
    path('system-admin/payments-history/<int:payment_id>/', payments_views.admin_payment_detail, name='system_admin_payment_detail'),
    path('system-admin/payments-history/<int:payment_id>/download/', payments_views.download_payment_receipt, name='system_admin_payment_receipt_download'),
    path('system-admin/penalty-processing/', views.admin_penalty_processing, name='system_admin_penalty_processing'),
    
    # System Admin API URLs
    path('system-admin/api/dashboard-stats/', views.admin_dashboard_api, name='system_admin_dashboard_api'),
    path('system-admin/api/loans-history/', views.admin_loans_history_api, name='system_admin_loans_history_api'),
    path('system-admin/api/payments-history/', views.admin_payments_history_api, name='system_admin_payments_history_api'),
    path('system-admin/api/history-analytics/', views.admin_history_analytics_api, name='system_admin_history_analytics_api'),
    
    # System Admin API proxies to other apps
    path('system-admin/api/activities/', views.system_admin_activities_api, name='system_admin_activities_api'),
    path('system-admin/api/activity-details/<int:activity_id>/', views.system_admin_activity_details_api, name='system_admin_activity_details_api'),
    path('system-admin/api/payments/', views.system_admin_payments_api, name='system_admin_payments_api'),
    path('system-admin/api/verify-payment/', views.system_admin_verify_payment_api, name='system_admin_verify_payment_api'),
    path('system-admin/api/mark-payment-verified/', views.system_admin_mark_payment_verified_api, name='system_admin_mark_payment_verified_api'),
    path('system-admin/api/notifications/', views.system_admin_notifications_api, name='system_admin_notifications_api'),
    path('system-admin/api/mark-read/', views.system_admin_mark_read_api, name='system_admin_mark_read_api'),
    path('system-admin/api/mark-all-read/', views.system_admin_mark_all_read_api, name='system_admin_mark_all_read_api'),
    path('system-admin/api/delete/', views.system_admin_delete_api, name='system_admin_delete_api'),
    path('system-admin/api/create/', views.system_admin_create_api, name='system_admin_create_api'),
    path('system-admin/api/search-users/', views.system_admin_search_users_api, name='system_admin_search_users_api'),
    path('system-admin/api/borrower-details/', views.admin_borrower_details_api, name='system_admin_borrower_details_api'),
    path('system-admin/api/penalty-processing/', views.system_admin_penalty_processing_api, name='system_admin_penalty_processing_api'),
    path('system-admin/api/penalty-stats/', views.system_admin_penalty_stats_api, name='system_admin_penalty_stats_api'),
    path('system-admin/api/penalty-logs/', views.system_admin_penalty_logs_api, name='system_admin_penalty_logs_api'),
    path('system-admin/api/penalty-scheduler/', views.system_admin_penalty_scheduler_api, name='system_admin_penalty_scheduler_api'),
    # API to check Django background task status for penalty processing
    path('system-admin/api/penalty-task-status/', views.system_admin_penalty_task_status_api, name='system_admin_penalty_task_status_api'),
    
    # System Admin loan API endpoints
    path('system-admin/api/loans/', views.system_admin_loans_api, name='system_admin_loans_api'),
    path('system-admin/api/loan-details/<int:loan_id>/', views.system_admin_loan_details_api, name='system_admin_loan_details_api'),
    path('system-admin/api/loans/<int:loan_id>/action/', views.system_admin_loan_action_api, name='system_admin_loan_action_api'),
    path('system-admin/api/loan-rejection-reasons/', views.system_admin_loan_rejection_reasons_api, name='system_admin_loan_rejection_reasons_api'),
    path('system-admin/api/branches/', views.system_admin_branches_api, name='system_admin_branches_api'),
    
    # System Admin messaging API endpoints
    path('system-admin/api/conversations/', views.system_admin_conversations_api, name='system_admin_conversations_api'),
    path('system-admin/api/conversations/<int:conversation_id>/messages/', views.system_admin_conversation_messages_api, name='system_admin_conversation_messages_api'),
    path('system-admin/api/conversations/<int:conversation_id>/', views.system_admin_delete_conversation_api, name='system_admin_delete_conversation_api'),
    path('system-admin/api/send-message/', views.system_admin_send_message_api, name='system_admin_send_message_api'),
    
    # Personal Details API endpoints
    path('api/user-activity/', views.api_user_activity, name='api_user_activity'),
    path('api/export-data/', views.api_export_user_data, name='api_export_user_data'),
    path('api/history-analytics/', views.user_history_analytics_api, name='user_history_analytics_api'),
    path('api/loans-history/', views.user_loans_history_api, name='user_loans_history_api'),
    path('api/payments-history/', views.user_payments_history_api, name='user_payments_history_api'),
    
    # System Admin profile-specific endpoints
    path('system-admin/upload-profile-picture/', views.system_admin_upload_profile_picture, name='system_admin_upload_profile_picture'),
    path('system-admin/export-data/', views.system_admin_export_data, name='system_admin_export_data'),
    path('system-admin/clear-sessions/', views.system_admin_clear_sessions, name='system_admin_clear_sessions'),
    
    path('contact/', views.contact, name='contact'),
    path('logout/', views.logout_view, name='logout'),
]
