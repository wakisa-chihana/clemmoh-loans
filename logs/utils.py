import threading
from django.contrib.contenttypes.models import ContentType

_local = threading.local()


def set_current_user(user):
    _local.current_user = user


def get_current_user():
    return getattr(_local, 'current_user', None)


def clear_current_user():
    if hasattr(_local, 'current_user'):
        del _local.current_user


def get_content_type_for_instance(instance):
    try:
        return ContentType.objects.get_for_model(instance.__class__)
    except Exception:
        return None
from .models import ActivityLog
from django.contrib.contenttypes.models import ContentType


def log_activity(user=None, action=None, obj=None, description=None, metadata=None, ip=None):
    """Create an ActivityLog entry.

    - `user`: optional user instance
    - `action`: short action string (required)
    - `obj`: optional model instance to link via generic FK
    - `description`: optional human-friendly text
    - `metadata`: optional dict (will be saved as JSON)
    - `ip`: optional IP address string
    """
    if action is None:
        action = 'action'

    ct = None
    object_id = None
    if obj is not None:
        try:
            ct = ContentType.objects.get_for_model(obj)
            object_id = getattr(obj, 'pk', None)
        except Exception:
            ct = None
            object_id = str(obj)

    ActivityLog.objects.create(
        user=user,
        action=action,
        description=description or '',
        content_type=ct,
        object_id=str(object_id) if object_id is not None else None,
        metadata=metadata or {},
        ip_address=ip,
    )
