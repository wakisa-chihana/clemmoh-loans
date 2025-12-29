from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.core.paginator import Paginator
from django.db.models import Q
from django.utils import timezone
from django.views.decorators.http import require_POST
import json
from .models import Notification
from events.models import GamificationEvent


@login_required
def user_notifications(request):
    """User notifications page"""
    if request.user.is_staff or request.user.is_superuser:
        return redirect('/system-admin/notifications/')
    context = {
        'page_title': 'Notifications',
        'breadcrumb': 'Notifications'
    }
    return render(request, 'systems_users/notifications.html', context)


@login_required
def admin_notifications(request):
    """Admin notifications page"""
    if not (request.user.is_staff or request.user.is_superuser):
        return redirect('users:dashboard')
    context = {
        'page_title': 'Notifications Management',
        'breadcrumb': 'Notifications'
    }
    return render(request, 'systems_admins/notifications.html', context)


@login_required
def api_notifications(request):
    """API endpoint to fetch notifications"""
    try:
        page = int(request.GET.get('page', 1))
        per_page = int(request.GET.get('per_page', 10))
        status = request.GET.get('status', 'all')  # all, read, unread
        search = request.GET.get('search', '')
        
        # Build query
        if request.user.is_staff:
            # Admin can see all notifications
            notifications = Notification.objects.all()
        else:
            # Regular users see only their notifications
            notifications = Notification.objects.filter(user=request.user)
        
        # Apply filters
        if status == 'read':
            notifications = notifications.filter(is_read=True)
        elif status == 'unread':
            notifications = notifications.filter(is_read=False)
        
        if search:
            notifications = notifications.filter(
                Q(message__icontains=search) |
                Q(type__icontains=search) |
                Q(user__first_name__icontains=search) |
                Q(user__last_name__icontains=search)
            )
        
        # Paginate
        paginator = Paginator(notifications, per_page)
        notifications_page = paginator.get_page(page)
        
        # Serialize notifications
        notifications_data = []
        for notification in notifications_page:
            notifications_data.append({
                'id': notification.id,
                'message': notification.message,
                'type': notification.type or 'general',
                'is_read': notification.is_read,
                'send_at': notification.send_at.isoformat(),
                'created_at': notification.created_at.isoformat(),
                'user': {
                    'id': notification.user.id,
                    'name': f"{notification.user.first_name} {notification.user.last_name}".strip(),
                    'email': notification.user.email
                },
                'time_ago': get_time_ago(notification.created_at)
            })
        
        return JsonResponse({
            'success': True,
            'notifications': notifications_data,
            'pagination': {
                'current_page': notifications_page.number,
                'total_pages': paginator.num_pages,
                'total': paginator.count,
                'has_next': notifications_page.has_next(),
                'has_previous': notifications_page.has_previous()
            },
            'stats': {
                'total': Notification.objects.filter(user=request.user).count() if not request.user.is_staff else Notification.objects.count(),
                'unread': Notification.objects.filter(user=request.user, is_read=False).count() if not request.user.is_staff else Notification.objects.filter(is_read=False).count(),
                'read': Notification.objects.filter(user=request.user, is_read=True).count() if not request.user.is_staff else Notification.objects.filter(is_read=True).count()
            }
        })
    
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


@login_required
@require_POST
def api_mark_notification_read(request):
    """API endpoint to mark notifications as read"""
    try:
        data = json.loads(request.body)
        notification_ids = data.get('notification_ids', [])
        
        if not notification_ids:
            return JsonResponse({
                'success': False,
                'error': 'No notification IDs provided'
            }, status=400)
        
        # Build query based on user permissions
        if request.user.is_staff:
            notifications = Notification.objects.filter(id__in=notification_ids)
        else:
            notifications = Notification.objects.filter(id__in=notification_ids, user=request.user)
        
        updated_count = notifications.update(is_read=True)
        
        return JsonResponse({
            'success': True,
            'updated_count': updated_count,
            'message': f'{updated_count} notification(s) marked as read'
        })
    
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


@login_required
@require_POST
def api_mark_notification_unread(request):
    """API endpoint to mark notifications as unread"""
    try:
        data = json.loads(request.body)
        notification_ids = data.get('notification_ids', [])
        
        if not notification_ids:
            return JsonResponse({
                'success': False,
                'error': 'No notification IDs provided'
            }, status=400)
        
        # Build query based on user permissions
        if request.user.is_staff:
            notifications = Notification.objects.filter(id__in=notification_ids)
        else:
            notifications = Notification.objects.filter(id__in=notification_ids, user=request.user)
        
        updated_count = notifications.update(is_read=False)
        
        return JsonResponse({
            'success': True,
            'updated_count': updated_count,
            'message': f'{updated_count} notification(s) marked as unread'
        })
    
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


@login_required
@require_POST
def api_mark_all_read(request):
    """API endpoint to mark all notifications as read"""
    try:
        if request.user.is_staff:
            # Admin can mark all notifications as read
            updated_count = Notification.objects.filter(is_read=False).update(is_read=True)
        else:
            # Regular users can only mark their notifications as read
            updated_count = Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
        
        return JsonResponse({
            'success': True,
            'updated_count': updated_count,
            'message': f'All {updated_count} unread notifications marked as read'
        })
    
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


@login_required
@require_POST
def api_delete_notifications(request):
    """API endpoint to delete notifications"""
    try:
        data = json.loads(request.body)
        notification_ids = data.get('notification_ids', [])
        
        if not notification_ids:
            return JsonResponse({
                'success': False,
                'error': 'No notification IDs provided'
            }, status=400)
        
        # Build query based on user permissions
        if request.user.is_staff:
            notifications = Notification.objects.filter(id__in=notification_ids)
        else:
            notifications = Notification.objects.filter(id__in=notification_ids, user=request.user)
        
        deleted_count = len(notification_ids)
        notifications.delete()
        
        return JsonResponse({
            'success': True,
            'deleted_count': deleted_count,
            'message': f'{deleted_count} notification(s) deleted'
        })
    
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


@login_required
@require_POST
def api_delete_all_notifications(request):
    """API endpoint to delete all notifications for the current user"""
    try:
        # Always delete only the current user's notifications
        # Staff users can use admin interface for system-wide operations
        deleted_count = Notification.objects.filter(user=request.user).delete()[0]
        message = f'All {deleted_count} of your notifications deleted'
        
        return JsonResponse({
            'success': True,
            'deleted_count': deleted_count,
            'message': message
        })
    
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


@login_required
@require_POST
def api_create_notification(request):
    """API endpoint to create notifications (admin only)"""
    if not request.user.is_staff:
        return JsonResponse({
            'success': False,
            'error': 'Permission denied'
        }, status=403)
    
    try:
        data = json.loads(request.body)
        user_ids = data.get('user_ids', [])
        message = data.get('message', '').strip()
        notification_type = data.get('type', 'general').strip()
        
        if not message:
            return JsonResponse({
                'success': False,
                'error': 'Message is required'
            }, status=400)
        
        if not user_ids:
            return JsonResponse({
                'success': False,
                'error': 'At least one user must be selected'
            }, status=400)
        
        # Create notifications for selected users
        from django.contrib.auth import get_user_model
        User = get_user_model()
        
        users = User.objects.filter(id__in=user_ids)
        notifications_created = []
        
        for user in users:
            notification = Notification.objects.create(
                user=user,
                message=message,
                type=notification_type
            )
            notifications_created.append(notification.id)
        
        return JsonResponse({
            'success': True,
            'created_count': len(notifications_created),
            'notification_ids': notifications_created,
            'message': f'{len(notifications_created)} notification(s) sent successfully'
        })
    
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


@login_required
def api_search_users(request):
    """API endpoint to search users (admin only)"""
    if not request.user.is_staff:
        return JsonResponse({
            'success': False,
            'error': 'Permission denied'
        }, status=403)
    
    try:
        query = request.GET.get('q', '').strip()
        
        if not query:
            return JsonResponse({
                'success': True,
                'users': []
            })
        
        from django.contrib.auth import get_user_model
        User = get_user_model()
        
        users = User.objects.filter(
            Q(first_name__icontains=query) |
            Q(last_name__icontains=query) |
            Q(email__icontains=query)
        ).exclude(id=request.user.id)[:10]  # Limit to 10 results
        
        users_data = []
        for user in users:
            users_data.append({
                'id': user.id,
                'name': f"{user.first_name} {user.last_name}".strip(),
                'email': user.email,
                'is_staff': user.is_staff
            })
        
        return JsonResponse({
            'success': True,
            'users': users_data
        })
    
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


def get_time_ago(datetime_obj):
    """Helper function to get human readable time ago"""
    now = timezone.now()
    diff = now - datetime_obj
    
    if diff.days > 0:
        return f"{diff.days} day{'s' if diff.days > 1 else ''} ago"
    elif diff.seconds > 3600:
        hours = diff.seconds // 3600
        return f"{hours} hour{'s' if hours > 1 else ''} ago"
    elif diff.seconds > 60:
        minutes = diff.seconds // 60
        return f"{minutes} minute{'s' if minutes > 1 else ''} ago"
    else:
        return "Just now"
