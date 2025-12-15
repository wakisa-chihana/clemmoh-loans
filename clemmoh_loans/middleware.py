from django.utils import timezone
from users.models import Device
import hashlib


class SecurityHeadersMiddleware:
    """
    Middleware to add security headers for production readiness.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        # Add security headers
        response['X-Content-Type-Options'] = 'nosniff'
        response['X-Frame-Options'] = 'DENY'
        response['X-XSS-Protection'] = '1; mode=block'
        response['Referrer-Policy'] = 'strict-origin-when-cross-origin'
        response['Permissions-Policy'] = 'geolocation=(), microphone=(), camera=()'

        # Content Security Policy for lock screen and auth pages
        if request.path.startswith('/lock-screen/') or request.path.startswith('/login/') or request.path.startswith('/2fa-verify/'):
            csp = (
                "default-src 'self'; "
                "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                "font-src 'self' https://fonts.gstatic.com https://fonts.googleapis.com; "
                "script-src 'self' 'unsafe-inline'; "
                "img-src 'self' data: https:; "
                "connect-src 'self'; "
                "frame-ancestors 'none'; "
                "form-action 'self';"
            )
            response['Content-Security-Policy'] = csp

        return response


class DeviceTrackingMiddleware:
    """
    Middleware to track user devices for security monitoring.
    Creates or updates Device records for authenticated users.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Process request before view
        if hasattr(request, 'user') and request.user.is_authenticated:
            self._track_device(request)

        # Get response
        response = self.get_response(request)

        # Process response after view (if needed)
        return response

    def _track_device(self, request):
        """Track device information for the authenticated user."""
        user = request.user
        user_agent = request.META.get('HTTP_USER_AGENT', '')
        ip_address = self._get_client_ip(request)

        if not user_agent or not ip_address:
            return

        # Create a unique identifier for this device/browser combination
        device_hash = hashlib.md5(f"{user.id}:{user_agent}:{ip_address}".encode()).hexdigest()

        # Try to get existing device or create new one
        device, created = Device.objects.get_or_create(
            device_hash=device_hash,
            defaults={
                'user': user,
                'device_name': self._extract_device_name(user_agent),
                'device_type': self._extract_device_type(user_agent),
                'os': self._extract_os(user_agent),
                'os_version': self._extract_os_version(user_agent),
                'browser': self._extract_browser(user_agent),
                'browser_version': self._extract_browser_version(user_agent),
                'ip_address': ip_address,
                'first_seen': timezone.now(),
                'is_trusted': True,  # Default to trusted for now
            }
        )

        if not created:
            # Update last seen
            device.last_seen = timezone.now()
            device.ip_address = ip_address  # Update IP in case it changed
            device.save(update_fields=['last_seen', 'ip_address'])

    def _get_client_ip(self, request):
        """Get the client's real IP address."""
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0].strip()
        else:
            ip = request.META.get('REMOTE_ADDR')
        return ip

    def _extract_device_name(self, user_agent):
        """Extract device name from user agent string."""
        # Simple extraction - can be improved with user-agents library
        if 'Mobile' in user_agent:
            return 'Mobile Device'
        elif 'Tablet' in user_agent:
            return 'Tablet'
        else:
            return 'Desktop Computer'

    def _extract_device_type(self, user_agent):
        """Extract device type."""
        if 'Mobile' in user_agent or 'Android' in user_agent or 'iPhone' in user_agent:
            return 'Mobile'
        elif 'Tablet' in user_agent or 'iPad' in user_agent:
            return 'Tablet'
        else:
            return 'Desktop'

    def _extract_os(self, user_agent):
        """Extract operating system."""
        if 'Windows' in user_agent:
            return 'Windows'
        elif 'Mac OS X' in user_agent or 'macOS' in user_agent:
            return 'macOS'
        elif 'Linux' in user_agent:
            return 'Linux'
        elif 'Android' in user_agent:
            return 'Android'
        elif 'iPhone' in user_agent or 'iPad' in user_agent:
            return 'iOS'
        else:
            return 'Unknown'

    def _extract_os_version(self, user_agent):
        """Extract OS version - simplified."""
        # This is basic - a proper parser would be better
        return 'Unknown'

    def _extract_browser(self, user_agent):
        """Extract browser name."""
        if 'Chrome' in user_agent and 'Edg' not in user_agent:
            return 'Chrome'
        elif 'Firefox' in user_agent:
            return 'Firefox'
        elif 'Safari' in user_agent and 'Chrome' not in user_agent:
            return 'Safari'
        elif 'Edg' in user_agent:
            return 'Edge'
        elif 'Opera' in user_agent:
            return 'Opera'
        else:
            return 'Unknown'

    def _extract_browser_version(self, user_agent):
        """Extract browser version - simplified."""
        # This is basic - a proper parser would be better
        return 'Unknown'