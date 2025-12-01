from django.urls import path
from . import views

app_name = 'messaging'

urlpatterns = [
    path('api/loan-rejection-reasons/', views.api_loan_rejection_reasons, name='api_loan_rejection_reasons'),
]
