from django.urls import path
from . import views

app_name = 'payments'

urlpatterns = [
    path('', views.payments_page, name='payments_page'),
    path('admin/', views.admin_payments, name='admin_payments'),
    path('api/health/', views.api_health_check, name='api_health_check'),
    path('api/admin/payments/', views.api_admin_payments, name='api_admin_payments'),
    path('api/user-loans/', views.api_user_loans, name='api_user_loans'),
    path('api/initiate-payment/', views.api_initiate_payment, name='api_initiate_payment'),
    path('api/verify-payment/', views.api_verify_payment, name='api_verify_payment'),
    path('api/mark-payment-verified/', views.api_mark_payment_verified, name='api_mark_payment_verified'),
    path('api/payment-status/<str:tx_ref>/', views.api_payment_status, name='api_payment_status'),
    path('api/payment-history/', views.api_user_payment_history, name='api_user_payment_history'),
    path('api/trigger-background-verification/', views.api_trigger_background_verification, name='api_trigger_background_verification'),
    path('webhook/', views.paychangu_webhook, name='paychangu_webhook'),
    path('return/', views.payment_return, name='payment_return'),
    path('success/', views.payment_success, name='payment_success'),
    path('cancel/', views.payment_cancel, name='payment_cancel'),
    path('receipt/<int:payment_id>/', views.payment_receipt, name='payment_receipt'),
]