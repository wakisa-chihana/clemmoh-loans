from django.utils.deprecation import MiddlewareMixin
from django.conf import settings
from .utils import set_current_user, clear_current_user
from .utils import get_content_type_for_instance
from .models import ActivityLog
import json


def _safe_body(request):
    # Return a small, safe summary of request body (avoid huge or binary data)
    try:
        if request.method in ('POST', 'PUT', 'PATCH'):
            data = request.POST.dict() if hasattr(request, 'POST') else {}
            # If JSON body
            if not data:
                try:
                    data = json.loads(request.body.decode('utf-8') or '{}')
                except Exception:
                    data = {'raw': request.body[:200].decode('utf-8', errors='replace')}
            # Remove sensitive keys
            for k in list(data.keys()):
                if 'password' in k.lower() or 'secret' in k.lower():
                    data[k] = '*****'
            return data
    except Exception:
        return None
    return None


class ActivityLoggingMiddleware(MiddlewareMixin):
    """Middleware that logs incoming requests as ActivityLog entries.

    Add `logs.middleware.ActivityLoggingMiddleware` to `MIDDLEWARE` in settings.
    """

    def process_request(self, request):
        # Store current user for use in signal handlers
        try:
            set_current_user(getattr(request, 'user', None))
        except Exception:
            pass

        # Build metadata
        metadata = {
            'method': request.method,
            'path': request.path,
            'GET': dict(request.GET),
        }

        body_summary = _safe_body(request)
        if body_summary:
            metadata['body'] = body_summary

        ip = None
        try:
            ip = request.META.get('HTTP_X_FORWARDED_FOR', '') or request.META.get('REMOTE_ADDR')
            if isinstance(ip, str) and ',' in ip:
                ip = ip.split(',')[0].strip()
        except Exception:
            ip = None

        # Create ActivityLog for the request; avoid recursive logging of ActivityLog model endpoints
        try:
            ActivityLog.objects.create(
                user=getattr(request, 'user', None) if getattr(request, 'user', None) and getattr(request.user, 'is_authenticated', False) else None,
                action=f"HTTP {request.method} {request.path}",
                description=f"Request to {request.path}",
                metadata=metadata,
                ip_address=ip,
            )
        except Exception:
            # Never let logging break the request pipeline
            pass

    def process_response(self, request, response):
        try:
            clear_current_user()
        except Exception:
            pass
        return response
