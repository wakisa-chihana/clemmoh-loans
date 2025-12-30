import threading
from django.contrib.contenttypes.models import ContentType
from django.http import HttpRequest
from django.utils import timezone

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


def get_client_ip(request):
    """Extract client IP address from request"""
    if not request:
        return None
    try:
        ip = request.META.get('HTTP_X_FORWARDED_FOR', '') or request.META.get('REMOTE_ADDR')
        if isinstance(ip, str) and ',' in ip:
            ip = ip.split(',')[0].strip()
        return ip
    except Exception:
        return None


def get_user_agent(request):
    """Extract user agent from request"""
    if not request:
        return None
    try:
        return request.META.get('HTTP_USER_AGENT', '')
    except Exception:
        return None


def sanitize_sensitive_data(data):
    """Remove sensitive data from logging metadata"""
    if not isinstance(data, dict):
        return data
    
    sensitive_keys = {
        'password', 'password_hash', 'token', 'secret', 'key', 'api_key',
        'access_token', 'refresh_token', 'session_key', 'csrf_token',
        'credit_card', 'card_number', 'cvv', 'social_security', 'ssn'
    }
    
    sanitized = {}
    for k, v in data.items():
        key_lower = k.lower()
        if any(sensitive in key_lower for sensitive in sensitive_keys):
            sanitized[k] = '***REDACTED***'
        elif isinstance(v, dict):
            sanitized[k] = sanitize_sensitive_data(v)
        else:
            sanitized[k] = v
    
    return sanitized


from .models import ActivityLog
from django.contrib.contenttypes.models import ContentType


def log_activity(user=None, action=None, obj=None, description=None, metadata=None, ip=None, request=None):
    """Create an ActivityLog entry.

    - `user`: optional user instance
    - `action`: short action string (required)
    - `obj`: optional model instance to link via generic FK
    - `description`: optional human-friendly text
    - `metadata`: optional dict (will be saved as JSON)
    - `ip`: optional IP address string
    - `request`: optional HttpRequest object for IP/user agent extraction
    """
    if action is None:
        action = 'action'

    # Extract IP and user agent from request if provided
    if request and isinstance(request, HttpRequest):
        if not ip:
            ip = get_client_ip(request)
        if not user and hasattr(request, 'user') and request.user.is_authenticated:
            user = request.user

    ct = None
    object_id = None
    if obj is not None:
        try:
            ct = ContentType.objects.get_for_model(obj)
            object_id = getattr(obj, 'pk', None)
        except Exception:
            ct = None
            object_id = str(obj)

    # Sanitize metadata
    if metadata:
        metadata = sanitize_sensitive_data(metadata)

    ActivityLog.objects.create(
        user=user,
        action=action,
        description=description or '',
        content_type=ct,
        object_id=str(object_id) if object_id is not None else None,
        metadata=metadata or {},
        ip_address=ip,
    )


def log_loan_activity(loan, action, user=None, description=None, metadata=None, request=None):
    """Log loan-specific activities"""
    from loans.models import Loan
    
    if not isinstance(loan, Loan):
        return
        
    enhanced_metadata = {
        'loan_id': loan.pk,
        'loan_amount': float(loan.amount),
        'loan_status': loan.status,
        'borrower_email': loan.user.email if loan.user else None,
        'admin_email': loan.admin.email if loan.admin else None,
    }
    
    if metadata:
        enhanced_metadata.update(metadata)
    
    log_activity(
        user=user,
        action=f"loan.{action}",
        obj=loan,
        description=description or f"Loan {action}",
        metadata=enhanced_metadata,
        request=request
    )
    
    # Also create specific LoanAudit entry
    try:
        from .models import LoanAudit
        LoanAudit.objects.create(
            loan=loan,
            action=action,
            performed_by=user,
            details=description or f"Loan {action}"
        )
    except Exception:
        pass


def log_payment_activity(payment, action, user=None, description=None, metadata=None, request=None):
    """Log payment-specific activities"""
    from payments.models import Payment
    
    if not isinstance(payment, Payment):
        return
        
    enhanced_metadata = {
        'payment_id': payment.pk,
        'payment_amount': float(payment.amount),
        'payment_status': payment.status,
        'loan_id': payment.loan.pk if payment.loan else None,
        'transaction_id': payment.transaction_id,
    }
    
    if metadata:
        enhanced_metadata.update(metadata)
    
    log_activity(
        user=user,
        action=f"payment.{action}",
        obj=payment,
        description=description or f"Payment {action}",
        metadata=enhanced_metadata,
        request=request
    )


def log_user_activity(target_user, action, performed_by=None, description=None, metadata=None, request=None):
    """Log user management activities"""
    from users.models import User
    
    if not isinstance(target_user, User):
        return
        
    enhanced_metadata = {
        'target_user_id': str(target_user.pk),
        'target_email': target_user.email,
        'performed_by_email': performed_by.email if performed_by else None,
    }
    
    if metadata:
        enhanced_metadata.update(metadata)
    
    log_activity(
        user=performed_by,
        action=f"user.{action}",
        obj=target_user,
        description=description or f"User {action}",
        metadata=enhanced_metadata,
        request=request
    )
    
    # Also create specific UserAudit entry
    try:
        from .models import UserAudit
        UserAudit.objects.create(
            user=target_user,
            action=action,
            performed_by=performed_by,
            details=description or f"User {action}"
        )
    except Exception:
        pass


def log_admin_activity(admin_user, action, performed_by=None, description=None, metadata=None, request=None):
    """Log admin-specific activities"""
    from users.models import User
    
    if not isinstance(admin_user, User):
        return
        
    enhanced_metadata = {
        'admin_user_id': str(admin_user.pk),
        'admin_email': admin_user.email,
        'performed_by_email': performed_by.email if performed_by else None,
    }
    
    if metadata:
        enhanced_metadata.update(metadata)
    
    log_activity(
        user=performed_by,
        action=f"admin.{action}",
        obj=admin_user,
        description=description or f"Admin {action}",
        metadata=enhanced_metadata,
        request=request
    )
    
    # Also create specific AdminAudit entry
    try:
        from .models import AdminAudit
        AdminAudit.objects.create(
            admin=admin_user,
            action=action,
            performed_by=performed_by,
            details=description or f"Admin {action}"
        )
    except Exception:
        pass


def log_security_event(event_type, severity='medium', user=None, description=None, metadata=None, request=None):
    """Log security-related events"""
    enhanced_metadata = {
        'event_type': event_type,
        'severity': severity,
        'timestamp': timezone.now().isoformat(),
    }
    
    if request:
        enhanced_metadata.update({
            'user_agent': get_user_agent(request),
            'ip_address': get_client_ip(request),
            'path': request.path if hasattr(request, 'path') else None,
            'method': request.method if hasattr(request, 'method') else None,
        })
    
    if metadata:
        enhanced_metadata.update(metadata)
    
    log_activity(
        user=user,
        action=f"security.{event_type}",
        description=description or f"Security event: {event_type}",
        metadata=enhanced_metadata,
        request=request
    )


def log_background_task(task_name, task_id=None, user=None, parameters=None, status='pending'):
    """Create a BackgroundTasksAudit entry for tracking background task execution.

    - `task_name`: name of the background task function (required)
    - `task_id`: optional unique task identifier
    - `user`: optional user who triggered the task
    - `parameters`: optional dict of parameters passed to the task
    - `status`: initial status ('pending', 'running', 'completed', 'failed', 'cancelled')
    """
    from .models import BackgroundTasksAudit
    
    # Sanitize parameters
    if parameters:
        parameters = sanitize_sensitive_data(parameters)
    
    return BackgroundTasksAudit.objects.create(
        task_name=task_name,
        task_id=task_id,
        user=user,
        status=status,
        parameters=parameters or {},
    )
