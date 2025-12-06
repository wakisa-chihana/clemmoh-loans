from django.urls import path
from . import views

app_name = 'messaging'

urlpatterns = [
    # Messaging pages
    path('user/', views.user_messaging, name='user_messaging'),
    path('admin/', views.admin_messaging, name='admin_messaging'),
    
    # API endpoints
    path('api/loan-rejection-reasons/', views.api_loan_rejection_reasons, name='api_loan_rejection_reasons'),
    path('api/conversations/', views.api_conversations, name='api_conversations'),
    path('api/conversations/<int:conversation_id>/messages/', views.api_conversation_messages, name='api_conversation_messages'),
    path('api/conversations/<int:conversation_id>/', views.api_delete_conversation, name='api_delete_conversation'),
    path('api/send-message/', views.api_send_message, name='api_send_message'),
    path('api/search-users/', views.api_search_users, name='api_search_users'),
    path('api/unread-messages-count/', views.api_unread_messages_count, name='api_unread_messages_count'),
]
