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
    path('api/conversations/search/', views.api_search_conversations, name='api_search_conversations'),
    path('api/conversations/<int:conversation_id>/messages/', views.api_conversation_messages, name='api_conversation_messages'),
    path('api/conversations/<int:conversation_id>/archive/', views.api_archive_conversation, name='api_archive_conversation'),
    path('api/conversations/<int:conversation_id>/unarchive/', views.api_unarchive_conversation, name='api_unarchive_conversation'),
    path('api/conversations/<int:conversation_id>/', views.api_delete_conversation, name='api_delete_conversation'),
    path('api/messages/<int:message_id>/reaction/', views.api_add_reaction, name='api_add_reaction'),
    path('api/send-message/', views.api_send_message, name='api_send_message'),
    path('api/search-users/', views.api_search_users, name='api_search_users'),
    path('api/get-support-user/', views.api_get_support_user, name='api_get_support_user'),
]
