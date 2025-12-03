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
                if 'password' in k.lower() or 'secret' in k.lower() or 'token' in k.lower():
                    data[k] = '*****'
            return data
    except Exception:
        return None
    return None


def _get_user_agent_info(user_agent_string):
    """Parse user agent string to extract browser and OS information"""
    if not user_agent_string:
        return {}
    
    info = {}
    ua_lower = user_agent_string.lower()
    
    # Browser detection
    if 'chrome' in ua_lower:
        info['browser'] = 'Chrome'
    elif 'firefox' in ua_lower:
        info['browser'] = 'Firefox'
    elif 'safari' in ua_lower and 'chrome' not in ua_lower:
        info['browser'] = 'Safari'
    elif 'edge' in ua_lower:
        info['browser'] = 'Edge'
    elif 'opera' in ua_lower:
        info['browser'] = 'Opera'
    else:
        info['browser'] = 'Unknown'
    
    # OS detection
    if 'windows' in ua_lower:
        info['os'] = 'Windows'
    elif 'mac os' in ua_lower or 'macos' in ua_lower:
        info['os'] = 'macOS'
    elif 'linux' in ua_lower:
        info['os'] = 'Linux'
    elif 'android' in ua_lower:
        info['os'] = 'Android'
    elif 'iphone' in ua_lower or 'ipad' in ua_lower:
        info['os'] = 'iOS'
    else:
        info['os'] = 'Unknown'
    
    # Device type detection
    if 'mobile' in ua_lower or 'android' in ua_lower or 'iphone' in ua_lower:
        info['device_type'] = 'Mobile'
    elif 'tablet' in ua_lower or 'ipad' in ua_lower:
        info['device_type'] = 'Tablet'
    else:
        info['device_type'] = 'Desktop'
    
    return info


def _is_sensitive_endpoint(path):
    """Check if the endpoint contains sensitive operations"""
    sensitive_patterns = [
        '/admin/',
        '/api/admin/',
        '/login',
        '/logout',
        '/password',
        '/register',
        '/verify',
        '/delete',
        '/export',
        '/bulk',
        '/payment'
    ]
    return any(pattern in path for pattern in sensitive_patterns)


def _should_log_request(request):
    """Determine if request should be logged based on path and other criteria"""
    path = request.path.lower()
    
    # Skip static files and common endpoints that don't need logging
    skip_patterns = [
        '/static/',
        '/media/',
        '/favicon.ico',
        '/robots.txt',
        '/health',
        '/ping',
        '/__debug__/',
        '/admin/jsi18n/',
        '/admin/autocomplete/'
    ]
    
    if any(pattern in path for pattern in skip_patterns):
        return False
    
    # Always log sensitive endpoints
    if _is_sensitive_endpoint(path):
        return True
    
    # Log POST/PUT/PATCH/DELETE requests
    if request.method in ['POST', 'PUT', 'PATCH', 'DELETE']:
        return True
    
    # Log authenticated user requests for important endpoints
    if hasattr(request, 'user') and request.user.is_authenticated:
        important_patterns = ['/dashboard', '/profile', '/loan', '/payment', '/document']
        if any(pattern in path for pattern in important_patterns):
            return True
    
    return False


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

        # Check if request should be logged
        if not _should_log_request(request):
            return
        
        # Extract IP address
        ip = None
        try:
            ip = request.META.get('HTTP_X_FORWARDED_FOR', '') or request.META.get('REMOTE_ADDR')
            if isinstance(ip, str) and ',' in ip:
                ip = ip.split(',')[0].strip()
        except Exception:
            ip = None

        # Extract and parse user agent
        user_agent = request.META.get('HTTP_USER_AGENT', '')
        user_agent_info = _get_user_agent_info(user_agent)

        # Build metadata
        metadata = {
            'method': request.method,
            'path': request.path,
            'GET': dict(request.GET),
            'user_agent_info': user_agent_info,
            'content_type': request.META.get('CONTENT_TYPE', ''),
            'content_length': request.META.get('CONTENT_LENGTH', 0),
            'http_host': request.META.get('HTTP_HOST', ''),
            'http_referer': request.META.get('HTTP_REFERER', ''),
            'is_sensitive': _is_sensitive_endpoint(request.path),
            'is_ajax': request.headers.get('X-Requested-With') == 'XMLHttpRequest',
        }

        # Add body summary for POST/PUT/PATCH requests
        body_summary = _safe_body(request)
        if body_summary:
            metadata['body'] = body_summary

        # Determine action type based on request
        action_type = "request"
        if _is_sensitive_endpoint(request.path):
            action_type = "sensitive_request"
        elif request.method in ['POST', 'PUT', 'PATCH', 'DELETE']:
            action_type = f"{request.method.lower()}_request"

        # Create ActivityLog for the request
        try:
            from .models import APIAudit
            
            # Create API audit for better tracking
            APIAudit.objects.create(
                endpoint=request.path,
                method=request.method,
                user=getattr(request, 'user', None) if getattr(request, 'user', None) and getattr(request.user, 'is_authenticated', False) else None,
                ip_address=ip,
                user_agent=user_agent,
                status_code=0,  # Will be updated in process_response
                request_params=metadata.get('GET', {}),
            )
            
            # Also create activity log for important requests
            ActivityLog.objects.create(
                user=getattr(request, 'user', None) if getattr(request, 'user', None) and getattr(request.user, 'is_authenticated', False) else None,
                action=f"HTTP {request.method} {request.path}",
                description=f"{action_type.title().replace('_', ' ')} to {request.path}",
                metadata=metadata,
                ip_address=ip,
            )
        except Exception:
            # Never let logging break the request pipeline
            pass

    def process_response(self, request, response):
        try:
            # Update API audit with response information
            if _should_log_request(request):
                from .models import APIAudit
                ip = request.META.get('HTTP_X_FORWARDED_FOR', '') or request.META.get('REMOTE_ADDR')
                if isinstance(ip, str) and ',' in ip:
                    ip = ip.split(',')[0].strip()
                
                try:
                    # Find the most recent API audit for this request
                    api_audit = APIAudit.objects.filter(
                        endpoint=request.path,
                        method=request.method,
                        ip_address=ip,
                        status_code=0
                    ).order_by('-created_at').first()
                    
                    if api_audit:
                        api_audit.status_code = response.status_code
                        api_audit.response_size_bytes = len(response.content) if hasattr(response, 'content') else 0
                        
                        # Add error details for error responses
                        if response.status_code >= 400:
                            try:
                                if hasattr(response, 'content'):
                                    content = response.content.decode('utf-8')[:500]
                                    api_audit.error_details = content
                            except:
                                pass
                        
                        api_audit.save(update_fields=['status_code', 'response_size_bytes', 'error_details'])
                        
                        # Log security events for failed requests
                        if response.status_code in [401, 403, 404] and _is_sensitive_endpoint(request.path):
                            from .utils import log_security_event
                            log_security_event(
                                event_type='unauthorized_access',
                                severity='medium' if response.status_code == 404 else 'high',
                                user=getattr(request, 'user', None) if hasattr(request, 'user') else None,
                                description=f"Access denied: {response.status_code} for {request.path}",
                                metadata={
                                    'status_code': response.status_code,
                                    'endpoint': request.path,
                                    'method': request.method
                                },
                                request=request
                            )
                except Exception:
                    pass
            
            clear_current_user()
        except Exception:
            pass
        return response
