from django.urls import path
from . import views

app_name = 'notifications'

urlpatterns = [
    # Notification pages
    path('user/', views.user_notifications, name='user_notifications'),
    path('admin/', views.admin_notifications, name='admin_notifications'),
    
    # API endpoints
    path('api/notifications/', views.api_notifications, name='api_notifications'),
    path('api/mark-read/', views.api_mark_notification_read, name='api_mark_notification_read'),
    path('api/mark-unread/', views.api_mark_notification_unread, name='api_mark_notification_unread'),
    path('api/mark-all-read/', views.api_mark_all_read, name='api_mark_all_read'),
    path('api/delete/', views.api_delete_notifications, name='api_delete_notifications'),
    path('api/delete-all/', views.api_delete_all_notifications, name='api_delete_all_notifications'),
    path('api/create/', views.api_create_notification, name='api_create_notification'),
    path('api/search-users/', views.api_search_users, name='api_search_users'),
]