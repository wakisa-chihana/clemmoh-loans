from django.urls import path
from .admin import PenaltyProcessingView, PenaltyExecutionHistoryView

urlpatterns = [
    path('', PenaltyProcessingView.as_view(), name='penalty_processing'),
    path('history/', PenaltyExecutionHistoryView.as_view(), name='penalty_execution_history'),
]