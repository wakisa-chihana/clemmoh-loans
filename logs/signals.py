from django.db.models.signals import post_save, post_delete
from django.dispatch import receiver
from django.contrib.contenttypes.models import ContentType
from .models import ActivityLog
from .utils import get_current_user, get_content_type_for_instance, log_activity
from django.contrib.auth.signals import user_logged_in, user_login_failed, user_logged_out


@receiver(post_save)
def log_model_save(sender, instance, created, **kwargs):
    # Skip ActivityLog itself to avoid recursion
    try:
        if sender.__name__ == 'ActivityLog':
            return
    except Exception:
        pass

    try:
        user = get_current_user()
        action = 'created' if created else 'updated'
        ct = get_content_type_for_instance(instance)
        object_id = str(getattr(instance, getattr(sender._meta, 'pk', 'id'), None) or getattr(instance, 'pk', None) or '')
        # Fallback: try instance.pk
        if not object_id:
            try:
                object_id = str(instance.pk)
            except Exception:
                object_id = ''

        # Build a short description and minimal metadata
        description = f"{sender.__name__} {action}"
        metadata = {}
        # Save ActivityLog
        ActivityLog.objects.create(
            user=user if getattr(user, 'is_authenticated', False) else None,
            action=f"{sender.__name__}.{action}",
            description=description,
            content_type=ct,
            object_id=object_id,
            metadata=metadata,
        )
    except Exception:
        # Do not break application if logging fails
        pass


@receiver(post_delete)
def log_model_delete(sender, instance, **kwargs):
    try:
        if sender.__name__ == 'ActivityLog':
            return
    except Exception:
        pass

    try:
        user = get_current_user()
        ct = get_content_type_for_instance(instance)
        object_id = str(getattr(instance, getattr(sender._meta, 'pk', 'id'), None) or getattr(instance, 'pk', None) or '')
        if not object_id:
            try:
                object_id = str(instance.pk)
            except Exception:
                object_id = ''

        description = f"{sender.__name__} deleted"
        ActivityLog.objects.create(
            user=user if getattr(user, 'is_authenticated', False) else None,
            action=f"{sender.__name__}.deleted",
            description=description,
            content_type=ct,
            object_id=object_id,
        )
    except Exception:
        pass


@receiver(user_logged_in)
def handle_user_logged_in(sender, request, user, **kwargs):
    try:
        ip = None
        try:
            ip = request.META.get('HTTP_X_FORWARDED_FOR', '') or request.META.get('REMOTE_ADDR')
            if isinstance(ip, str) and ',' in ip:
                ip = ip.split(',')[0].strip()
        except Exception:
            ip = None

        try:
            log_activity(
                user=user,
                action='user_logged_in',
                obj=user,
                description='User logged in',
                metadata={'path': getattr(request, 'path', None)},
                ip=ip,
            )
        except Exception:
            pass
    except Exception:
        pass


@receiver(user_login_failed)
def handle_user_login_failed(sender, credentials, request, **kwargs):
    try:
        ip = None
        try:
            ip = request.META.get('HTTP_X_FORWARDED_FOR', '') or request.META.get('REMOTE_ADDR')
            if isinstance(ip, str) and ',' in ip:
                ip = ip.split(',')[0].strip()
        except Exception:
            ip = None

        # Do NOT log passwords. Keep only non-sensitive identifiers.
        username = None
        try:
            username = credentials.get('username') or credentials.get('email')
        except Exception:
            try:
                username = str(credentials)
            except Exception:
                username = None

        try:
            log_activity(
                user=None,
                action='user_login_failed',
                description=f'Failed login attempt for {username or "unknown"}',
                metadata={'identifier': username},
                ip=ip,
            )
        except Exception:
            pass
    except Exception:
        pass


@receiver(user_logged_out)
def handle_user_logged_out(sender, request, user, **kwargs):
    try:
        ip = None
        try:
            ip = request.META.get('HTTP_X_FORWARDED_FOR', '') or request.META.get('REMOTE_ADDR')
            if isinstance(ip, str) and ',' in ip:
                ip = ip.split(',')[0].strip()
        except Exception:
            ip = None

        try:
            log_activity(
                user=user if getattr(user, 'is_authenticated', False) else None,
                action='user_logged_out',
                obj=user,
                description='User logged out',
                metadata={'path': getattr(request, 'path', None)},
                ip=ip,
            )
        except Exception:
            pass
    except Exception:
        pass
