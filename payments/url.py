from django.urls import path
from . import views

app_name = 'payments'

urlpatterns = [
    path('', views.payments_page, name='payments_page'),
    path('api/user-loans/', views.api_user_loans, name='api_user_loans'),
    path('api/initiate-payment/', views.api_initiate_payment, name='api_initiate_payment'),
    path('webhook/', views.paychangu_webhook, name='paychangu_webhook'),
    path('success/', views.payment_success, name='payment_success'),
    path('cancel/', views.payment_cancel, name='payment_cancel'),
]