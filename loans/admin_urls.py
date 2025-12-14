from django.urls import path
from .admin import PenaltyProcessingView

urlpatterns = [
    path('', PenaltyProcessingView.as_view(), name='penalty_processing'),
]