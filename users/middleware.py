# users/middleware.py
from django.shortcuts import redirect
from django.urls import reverse
from django.http import HttpResponseForbidden

class TemplateAccessControlMiddleware:
    """
    Middleware to enforce template access control and session lock checking.
    - Admins can only access systems_admins templates via /system-admin/ URLs
    - Users can only access systems_users templates via regular URLs
    - Check for locked sessions and redirect to lock screen
    """
    
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Skip for unauthenticated users, static files, and API endpoints
        # Allow API endpoints anywhere under the site (e.g. /messaging/api/, /system-admin/api/)
        if (not request.user.is_authenticated or 
            request.path.startswith('/static/') or
            request.path.startswith('/media/') or
            '/api/' in request.path or
            request.path in ['/', '/login/', '/signup/', '/blog.html', '/blog-details.html', '/lock-screen/']):
            return self.get_response(request)
        
        # Check if session is locked
        if request.session.get('locked', False):
            return redirect(f'/lock-screen/?next={request.path}')
        
        # Update last activity
        from django.utils import timezone
        request.session['last_activity'] = timezone.now().isoformat()
        
        # Check admin access control
        if getattr(request.user, 'is_staff', False) or request.user.is_superuser:
            # Admins trying to access user areas
            if (request.path.startswith('/dashboard/') or
                request.path.startswith('/personal-details/') or 
                request.path.startswith('/account-settings/') or
                request.path.startswith('/messaging/') or
                request.path.startswith('/notifications/') or
                request.path.startswith('/payments/') and not request.path.startswith('/system-admin/')):
                return redirect('/system-admin/dashboard/')
        
        else:
            # Regular users trying to access admin areas
            if request.path.startswith('/system-admin/'):
                return redirect('/dashboard/')
        
        return self.get_response(request)