from django.utils import timezone
from users.models import Device
import hashlib
from user_agents import parse
from django.conf import settings


class SecurityHeadersMiddleware:
    """
    Middleware to add security headers for production readiness.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        # Check if this is a payment-related page (support both /payments/ and /systems_users/payments/)
        is_payment_page = (
            request.path.startswith('/payments/') or
            request.path.startswith('/systems_users/payments/')
        )

        # Add security headers
        response['X-Content-Type-Options'] = 'nosniff'
        
        # Relax X-Frame-Options for payment pages to allow PayChangu iframes
        if not is_payment_page:
            response['X-Frame-Options'] = 'DENY'
        else:
            response['X-Frame-Options'] = 'SAMEORIGIN'  # Allow iframes from same origin
            
        response['X-XSS-Protection'] = '1; mode=block'
        response['Referrer-Policy'] = 'strict-origin-when-cross-origin'
        response['Permissions-Policy'] = 'geolocation=(), microphone=(), camera=()'

        # Additional security headers - relax for payment pages
        response['X-Permitted-Cross-Domain-Policies'] = 'none'

        if is_payment_page:
            # Relax cross-origin policies for payment integration
            response['Cross-Origin-Embedder-Policy'] = 'unsafe-none'
            response['Cross-Origin-Opener-Policy'] = 'unsafe-none'
            response['Cross-Origin-Resource-Policy'] = 'cross-origin'
        else:
            response['Cross-Origin-Embedder-Policy'] = 'unsafe-none'
            response['Cross-Origin-Opener-Policy'] = 'unsafe-none'
            response['Cross-Origin-Resource-Policy'] = 'cross-origin'

        # Skip CSP in DEBUG mode
        if settings.DEBUG:
            return response

        # Shared CDN sources used across all pages
        CDN_STYLE = (
            "https://fonts.googleapis.com "
            "https://cdn.jsdelivr.net "
            "https://cdnjs.cloudflare.com "
            "https://unpkg.com"
        )
        CDN_FONT = (
            "https://fonts.gstatic.com "
            "https://fonts.googleapis.com "
            "https://cdn.jsdelivr.net "
            "https://cdnjs.cloudflare.com "
            "https://unpkg.com"
        )
        CDN_SCRIPT = (
            "https://cdn.jsdelivr.net "
            "https://cdnjs.cloudflare.com "
            "https://unpkg.com "
            "https://code.jquery.com"
        )

        # Content Security Policy
        if request.path.startswith('/lock-screen/') or request.path.startswith('/login/') or request.path.startswith('/2fa-verify/'):
            csp = (
                "default-src 'self'; "
                f"style-src 'self' 'unsafe-inline' {CDN_STYLE}; "
                f"font-src 'self' data: {CDN_FONT}; "
                f"script-src 'self' 'unsafe-inline' 'unsafe-eval' {CDN_SCRIPT}; "
                "img-src 'self' data: blob: https:; "
                f"connect-src 'self' ws: wss: {CDN_SCRIPT}; "
                "frame-src 'self' blob:; "
                "worker-src 'self' blob:; "
                "frame-ancestors 'none'; "
                "form-action 'self';"
            )
            response['Content-Security-Policy'] = csp

        elif is_payment_page:
            # Relaxed CSP for payment pages to allow PayChangu integration
            # PayChangu requires extensive permissions for inline checkout
            csp = (
                "default-src 'self' https://in.paychangu.com https://api.paychangu.com; "
                f"style-src 'self' 'unsafe-inline' {CDN_STYLE} https://in.paychangu.com https://api.paychangu.com; "
                f"font-src 'self' data: {CDN_FONT} https://in.paychangu.com; "
                f"script-src 'self' 'unsafe-inline' 'unsafe-eval' {CDN_SCRIPT} https://in.paychangu.com https://api.paychangu.com; "
                "img-src 'self' data: blob: https: https://in.paychangu.com; "
                "connect-src 'self' ws: wss: https: https://api.paychangu.com https://in.paychangu.com https://paychangu.com; "
                "frame-src 'self' blob: https: https://in.paychangu.com https://api.paychangu.com; "
                "worker-src 'self' blob: https://in.paychangu.com; "
                "media-src 'self' https:; "
                "frame-ancestors 'self'; "
                "form-action 'self' https://in.paychangu.com https://api.paychangu.com; "
                "object-src 'none'; "
                "base-uri 'self';"
            )
            response['Content-Security-Policy'] = csp

        else:
            # General CSP for all other pages
            csp = (
                "default-src 'self'; "
                f"style-src 'self' 'unsafe-inline' {CDN_STYLE}; "
                f"font-src 'self' data: {CDN_FONT}; "
                f"script-src 'self' 'unsafe-inline' 'unsafe-eval' {CDN_SCRIPT}; "
                "img-src 'self' data: blob: https:; "
                f"connect-src 'self' ws: wss: {CDN_SCRIPT}; "
                "frame-src 'self' blob:; "
                "worker-src 'self' blob:; "
                "frame-ancestors 'none'; "
                "form-action 'self'; "
                "object-src 'none'; "
                "base-uri 'self';"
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
        session_key = request.session.session_key

        if not user_agent or not ip_address or not session_key:
            return

        # Create a unique identifier for this device/browser combination
        device_hash = hashlib.md5(f"{user.id}:{user_agent}:{ip_address}".encode()).hexdigest()

        try:
            # Parse user agent for better device info
            ua = parse(user_agent)
        except Exception:
            # Fallback if parsing fails
            ua = None

        # Try to get existing device or create new one
        # Wrap in error handling to deal with race conditions
        max_retries = 3
        for attempt in range(max_retries):
            try:
                device, created = Device.objects.get_or_create(
                    device_hash=device_hash,
                    defaults={
                        'user': user,
                        'session_key': session_key,
                        'device_name': self._extract_device_name(ua) if ua else 'Unknown Device',
                        'device_type': self._extract_device_type(ua) if ua else 'Unknown',
                        'os': ua.os.family if ua else 'Unknown',
                        'os_version': ua.os.version_string if ua else 'Unknown',
                        'browser': ua.browser.family if ua else 'Unknown',
                        'browser_version': ua.browser.version_string if ua else 'Unknown',
                        'ip_address': ip_address,
                        'first_seen': timezone.now(),
                        'is_trusted': True,
                    }
                )
                break  # Successfully got or created, exit retry loop
            except Exception as e:
                if attempt == max_retries - 1:
                    # Last attempt failed, log it but don't crash the middleware
                    import sys
                    print(f"Failed to track device after {max_retries} attempts: {e}", file=sys.stderr)
                    return

        if not created:
            # Update last seen and potentially device info if it was incomplete
            device.last_seen = timezone.now()
            device.ip_address = ip_address
            device.session_key = session_key

            # Update device info if it was previously unknown
            if ua and (device.device_name == 'Unknown Device' or device.os == 'Unknown'):
                device.device_name = self._extract_device_name(ua)
                device.device_type = self._extract_device_type(ua)
                device.os = ua.os.family
                device.os_version = ua.os.version_string
                device.browser = ua.browser.family
                device.browser_version = ua.browser.version_string
                device.save(update_fields=[
                    'last_seen', 'ip_address', 'session_key',
                    'device_name', 'device_type', 'os', 'os_version',
                    'browser', 'browser_version'
                ])
            else:
                device.save(update_fields=['last_seen', 'ip_address', 'session_key'])

    def _get_client_ip(self, request):
        """Get the client's real IP address."""
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0].strip()
        else:
            ip = request.META.get('REMOTE_ADDR')
        return ip

    def _extract_device_name(self, ua):
        """Extract device name from parsed user agent."""
        if ua.is_mobile:
            return f"{ua.device.brand} {ua.device.model}" if ua.device.brand and ua.device.model else 'Mobile Device'
        elif ua.is_tablet:
            return f"{ua.device.brand} {ua.device.model}" if ua.device.brand and ua.device.model else 'Tablet'
        elif ua.is_pc:
            return 'Desktop Computer'
        else:
            return 'Unknown Device'

    def _extract_device_type(self, ua):
        """Extract device type from parsed user agent."""
        if ua.is_mobile:
            return 'Mobile'
        elif ua.is_tablet:
            return 'Tablet'
        elif ua.is_pc:
            return 'Desktop'
        else:
            return 'Unknown'


class BrokenPipeMiddleware:
    """
    Middleware to gracefully handle broken pipe errors.
    Prevents noisy error logs when clients disconnect abruptly.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            response = self.get_response(request)
        except BrokenPipeError:
            # Client disconnected, return a minimal response
            from django.http import HttpResponse
            return HttpResponse('', status=200)
        except ConnectionError:
            # Handle other connection errors gracefully
            from django.http import HttpResponse
            return HttpResponse('', status=200)
        return response