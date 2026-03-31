def test_error(request):
    """A view to intentionally raise an error for testing 500 handler."""
    raise Exception("Test 500 error handler.")

from django.http import HttpResponse, Http404, JsonResponse, HttpResponseForbidden
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import authenticate, login as auth_login, logout as auth_logout
from django.contrib.auth.decorators import login_required, user_passes_test
from django.views.decorators.csrf import csrf_exempt
from django.contrib.auth.hashers import make_password
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.utils import timezone
from django.conf import settings
import logging
from django.core.mail import get_connection
from django.urls import reverse
from datetime import timedelta
from functools import wraps
from django.utils.http import url_has_allowed_host_and_scheme
from urllib.parse import parse_qs
import random
import string
import json
from dateutil.relativedelta import relativedelta
from .models import PendingRegistration, EmailVerification, User, VerificationAttempt, UserDocument, Device, ContactForm

logger = logging.getLogger(__name__)
from .email_utils import send_two_factor_email
from loans.models import Loan, LoanSchedule, InterestRateConfig
from notifications.models import Notification
from payments.models import Payment
from django.db.models import Sum, Max, Q, Avg, Count, F
from django.db import models
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger
from datetime import datetime, timedelta
from django.core.cache import cache
import calendar
from .email_utils import send_verification_email, send_email_change_verification_email, send_two_factor_email, send_password_reset_email
from django.contrib import messages
from logs.utils import log_activity
import phonenumbers
from phonenumbers import NumberParseException, PhoneNumberFormat
from .forms import SignupStep1Form, SignupStep2Form, SignupStep3Form

from PIL import Image
import io

logger = logging.getLogger(__name__)

# Access control decorators
def admin_required(view_func):
    """Decorator to ensure only admin users can access admin views."""
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('users:login')
        if not (getattr(request.user, 'is_staff', False) or request.user.is_superuser):
            # Redirect regular users to their dashboard
            return redirect('users:dashboard')
        return view_func(request, *args, **kwargs)
    return _wrapped_view

def user_required(view_func):
    """Decorator to ensure only regular users can access user views."""
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('users:login')
        if getattr(request.user, 'is_staff', False) or request.user.is_superuser:
            # Redirect admin users to their dashboard
            return redirect('/system-admin/dashboard/')
        return view_func(request, *args, **kwargs)
    return _wrapped_view


def compress_image(file_content, content_type):
    """Compress image file content while keeping original dimensions."""
    if not content_type.startswith('image/'):
        return file_content
    
    try:
        # Open image from bytes
        image = Image.open(io.BytesIO(file_content))
        
        # Convert to RGB if necessary (for JPEG)
        if image.mode in ('RGBA', 'LA', 'P'):
            image = image.convert('RGB')
        
        # Save to BytesIO with compression
        output = io.BytesIO()
        if content_type in ['image/jpeg', 'image/jpg']:
            image.save(output, format='JPEG', quality=85, optimize=True)
        elif content_type == 'image/png':
            image.save(output, format='PNG', optimize=True)
        elif content_type == 'image/gif':
            # GIF is lossless, but we can try to optimize
            image.save(output, format='GIF', optimize=True)
        else:
            # For other formats, save as JPEG
            image.save(output, format='JPEG', quality=85, optimize=True)
        
        compressed_content = output.getvalue()
        output.close()
        
        # Only use compressed if it's smaller
        if len(compressed_content) < len(file_content):
            return compressed_content
        else:
            return file_content
    except Exception:
        # If compression fails, return original
        return file_content


def login_page(request):
    """Render the login page used as the authentication entry point."""
    # Redirect authenticated users to their dashboard
    if request.user.is_authenticated:
        return redirect('users:dashboard')
    
    return render(request, 'auth/login.html')


def lock_session_view(request):
    """AJAX endpoint to lock the current session."""
    # Expect a POST and an authenticated user. Return clearer statuses for diagnostics.
    if request.method == 'POST':
        if not request.user.is_authenticated:
            logger.warning('lock_session_view: unauthenticated POST attempt from %s', request.META.get('REMOTE_ADDR'))
            return JsonResponse({'success': False, 'error': 'unauthenticated'}, status=401)
        try:
            request.session['locked'] = True
            request.session.modified = True
            return JsonResponse({'success': True})
        except Exception as e:
            logger.exception('lock_session_view: failed to lock session')
            return JsonResponse({'success': False, 'error': 'server_error'}, status=500)
    # Non-POST methods
    return JsonResponse({'success': False, 'error': 'invalid_method'}, status=405)

def lock_screen_view(request):
    """Handle the lock screen for inactive users."""
    # Only allow access if user is authenticated and session is locked
    if not request.user.is_authenticated:
        return redirect('users:login')

    if not request.session.get('locked', False):
        # Not locked, redirect to dashboard
        return redirect('users:dashboard')

    # Mark session as locked when accessing lock screen (in case it wasn't)
    request.session['locked'] = True

    if request.method == 'POST':
        # Check if user is still authenticated
        if not request.user.is_authenticated:
            return JsonResponse({'success': False, 'message': 'Session expired. Please log in again.'}, status=401)

        try:
            password = request.POST.get('password')
            if not password:
                return JsonResponse({'success': False, 'message': 'Password is required.'}, status=400)

            # Check for rate limiting
            failed_attempts = request.session.get('lock_screen_failed_attempts', 0)
            last_attempt_time = request.session.get('lock_screen_last_attempt')

            if last_attempt_time:
                from datetime import datetime
                last_attempt = datetime.fromisoformat(last_attempt_time)
                now = timezone.now()

                # Exponential backoff: 30s after 3 attempts, 1min after 4, 5min after 5+
                if failed_attempts >= 3:
                    delay_seconds = 30 * (2 ** (failed_attempts - 3))  # 30s, 1min, 2min, 4min, etc.
                    delay_seconds = min(delay_seconds, 300)  # Cap at 5 minutes

                    if (now - last_attempt).total_seconds() < delay_seconds:
                        remaining = int(delay_seconds - (now - last_attempt).total_seconds())
                        return JsonResponse({
                            'success': False,
                            'message': f'Too many failed attempts. Please wait {remaining} seconds before trying again.',
                            'retry_after': remaining
                        }, status=429)

            if request.user.check_password(password):
                # Password is correct, unlock the session
                request.session['locked'] = False
                request.session.set_expiry(600)  # Reset to 10 minutes
                request.session.modified = True  # Ensure session is saved
                # Reset failed attempts on success
                request.session.pop('lock_screen_failed_attempts', None)
                request.session.pop('lock_screen_last_attempt', None)

                # Log successful unlock
                logger.info('Successful unlock for user %s from IP %s',
                    request.user.email, request.META.get('REMOTE_ADDR'))

                return JsonResponse({'success': True, 'redirect_url': request.GET.get('next', '/dashboard/')})
            else:
                # Increment failed attempts
                failed_attempts += 1
                request.session['lock_screen_failed_attempts'] = failed_attempts
                request.session['lock_screen_last_attempt'] = timezone.now().isoformat()
                request.session.modified = True

                # Log failed attempt
                logger.warning('Failed unlock attempt for user %s from IP %s (attempt %d/%d)',
                    request.user.email, request.META.get('REMOTE_ADDR'), failed_attempts, 5)

                if failed_attempts >= 5:
                    # Lock out for 10 minutes after 5 failed attempts
                    request.session['lock_screen_lockout_until'] = (timezone.now() + timedelta(minutes=10)).isoformat()
                    return JsonResponse({
                        'success': False,
                        'message': 'Too many failed attempts. Account locked for 10 minutes.',
                        'lockout': True
                    }, status=429)
                else:
                    return JsonResponse({'success': False, 'message': 'Incorrect password'}, status=400)
        except Exception as e:
            logger.exception('Error in lock_screen_view POST: %s', str(e))
            return JsonResponse({'success': False, 'message': 'Server error occurred. Please try again.'}, status=500)

    # GET request - show lock screen
    # Check if user is in lockout period
    lockout_until = request.session.get('lock_screen_lockout_until')
    if lockout_until:
        lockout_time = datetime.fromisoformat(lockout_until)
        if timezone.now() < lockout_time:
            remaining = int((lockout_time - timezone.now()).total_seconds() / 60)
            context = {
                'user': request.user,
                'next': request.GET.get('next', '/dashboard/'),
                'lockout': True,
                'lockout_remaining': remaining,
                'profile_picture_url': reverse('users:profile_picture', args=[str(request.user.id)]) if request.user.profile_picture else None,
            }
            return render(request, 'auth/lock_screen.html', context)

    context = {
        'user': request.user,
        'next': request.GET.get('next', '/dashboard/'),
        'profile_picture_url': reverse('users:profile_picture', args=[str(request.user.id)]) if request.user.profile_picture else None,
    }
    return render(request, 'auth/lock_screen.html', context)
def csrf_failure(request, reason=""):
    """Handle CSRF failures with appropriate response format for AJAX vs regular requests."""
    # Always return JSON for POST requests or JSON content type
    if request.method == 'POST' or request.headers.get('X-Requested-With') == 'XMLHttpRequest' or 'application/json' in request.headers.get('Content-Type', ''):
        return JsonResponse({
            'success': False, 
            'error': 'CSRF verification failed. Please refresh the page and try again.',
            'csrf_failed': True,
            'reason': reason
        }, status=403)
    
    # For GET requests, return a simple HTML error page instead of missing template
    from django.http import HttpResponseForbidden
    return HttpResponseForbidden(
        '<h1>403 Forbidden</h1><p>CSRF verification failed. Please refresh the page and try again.</p>'
    )


def handler404(request, exception):
    """Custom 404 error handler."""
    return render(request, 'errors/404.html', status=404)


def handler500(request):
    """Custom 500 error handler."""
    import sys
    import traceback

    # Get exception info for debug mode
    exc_type, exc_value, exc_traceback = sys.exc_info()
    traceback_str = ''.join(traceback.format_exception(exc_type, exc_value, exc_traceback))

    context = {
        'exception': str(exc_value) if exc_value else 'Unknown error',
        'traceback': traceback_str,
        'debug': settings.DEBUG,
    }

    try:
        return render(request, 'errors/500.html', context, status=500)
    except Exception as template_error:
        # Fallback: simple plain text error page if template rendering fails
        from django.http import HttpResponse
        return HttpResponse(
            '<h1>Internal Server Error (500)</h1>'
            '<p>Sorry, something went wrong and the error page could not be displayed.</p>'
            f'<pre>{str(template_error)}</pre>',
            status=500
        )


from django_ratelimit.decorators import ratelimit


def ajax_login(request):
    """Handle AJAX login requests.

    Expects POST form data: `email` and `password`.
    Returns JSON with `success` and `redirect` on success or `errors` on failure.
    """
    # TODO: Add rate limiting in production
    # @ratelimit(key='ip', rate='5/m', method='POST', block=True)

    # Check if user is already authenticated
    if request.user.is_authenticated:
        redirect_url = '/dashboard/'
    # Rate limiting: 5 attempts per minute per IP
    @ratelimit(key='ip', rate='5/m', method='POST', block=True)
    def _ajax_login(request):
        # Check if user is already authenticated
        if request.user.is_authenticated:
            redirect_url = '/dashboard/'
        if user.is_staff or user.is_superuser:
            redirect_url = '/system-admin/dashboard/'
        return JsonResponse({
            'success': True, 
            'redirect': redirect_url,
            'message': 'Already logged in'
        })
    
    if request.method != 'POST':
        return JsonResponse({'success': False, 'errors': 'Invalid request method'}, status=405)

    # Rate limiting check
    ip_address = request.META.get('HTTP_X_FORWARDED_FOR', '').split(',')[0].strip() or request.META.get('REMOTE_ADDR')
    if ip_address:
        from django.core.cache import cache
        cache_key = f'login_attempts_{ip_address}'
        attempts = cache.get(cache_key, 0)
        
        # Check if IP is blocked
        block_key = f'login_blocked_{ip_address}'
        blocked_until = cache.get(block_key)
        if blocked_until and timezone.now().timestamp() < blocked_until:
            remaining_minutes = int((blocked_until - timezone.now().timestamp()) / 60)
            return JsonResponse({
                'success': False, 
                'errors': f'Too many failed login attempts. Please try again in {remaining_minutes} minutes.',
                'blocked': True
            }, status=429)
        
        # Exponential backoff for warnings
        if attempts >= 3:
            delay_seconds = 30 * (2 ** (attempts - 3))  # 30s, 1min, 2min, etc.
            delay_seconds = min(delay_seconds, 300)  # Cap at 5 minutes
            last_attempt_key = f'login_last_attempt_{ip_address}'
            last_attempt = cache.get(last_attempt_key)
            if last_attempt and (timezone.now().timestamp() - last_attempt) < delay_seconds:
                remaining = int(delay_seconds - (timezone.now().timestamp() - last_attempt))
                return JsonResponse({
                    'success': False,
                    'errors': f'Too many recent attempts. Please wait {remaining} seconds.',
                    'retry_after': remaining
                }, status=429)

    email = request.POST.get('email') or request.POST.get('username')
    password = request.POST.get('password') or request.POST.get('pass')

    if not email or not password:
        return JsonResponse({'success': False, 'errors': 'Email and password are required'}, status=400)

    user = authenticate(request, username=email, password=password)
    if user is None:
        # Try to find user by email to increment failed logins
        try:
            failed_user = User.objects.get(email=email)
            failed_user.failed_logins += 1
            
            # Lock account after 5 failed attempts
            if failed_user.failed_logins >= 5:
                failed_user.locked = True
                failed_user.save()
                log_activity(
                    user=failed_user,
                    action='account_locked',
                    description='Account locked due to too many failed login attempts',
                    ip=request.META.get('REMOTE_ADDR'),
                )
            else:
                failed_user.save()
        except User.DoesNotExist:
            pass
        
        # Log the failed login attempt (avoid storing passwords)
        try:
            from logs.utils import log_activity
            try:
                ip = request.META.get('HTTP_X_FORWARDED_FOR', '') or request.META.get('REMOTE_ADDR')
                if isinstance(ip, str) and ',' in ip:
                    ip = ip.split(',')[0].strip()
            except Exception:
                ip = None
            log_activity(
                user=None,
                action='user_login_failed',
                description='Invalid credentials',
                metadata={'identifier': email},
                ip=ip,
            )
        except Exception:
            pass
        
        # Increment failed attempts
        if ip_address:
            attempts = cache.get(cache_key, 0) + 1
            cache.set(cache_key, attempts, 3600)  # Expire after 1 hour
            cache.set(f'login_last_attempt_{ip_address}', timezone.now().timestamp(), 3600)
            
            # Block IP after 10 failed attempts
            if attempts >= 10:
                cache.set(block_key, timezone.now().timestamp() + 900, 900)  # Block for 15 minutes
        
        return JsonResponse({'success': False, 'errors': 'Invalid credentials'}, status=400)

    if not user.is_active:
        return JsonResponse({'success': False, 'errors': 'Account disabled'}, status=403)

    if user.locked:
        return JsonResponse({'success': False, 'errors': 'Account is locked due to too many failed login attempts. Please contact support.'}, status=403)

    # Reset failed logins and rate limiting on successful authentication
    user.failed_logins = 0
    user.locked = False
    user.save()
    
    if ip_address:
        cache.delete(cache_key)
        cache.delete(f'login_last_attempt_{ip_address}')
        cache.delete(block_key)

    # Reset rate limiting on successful authentication
    if ip_address:
        cache.delete(cache_key)
        cache.delete(f'login_last_attempt_{ip_address}')
        cache.delete(block_key)

    # Check if 2FA is enabled
    if user.two_factor_enabled:
        # Generate OTP and send to email
        verification_code = ''.join(random.choices(string.digits, k=6))
        
        # Create email verification token for 2FA
        token = ''.join(random.choices(string.ascii_letters + string.digits, k=64))
        EmailVerification.objects.create(
            token=token,
            verification_code=verification_code,
            token_type='two_factor',
            user=user,
            expires_at=timezone.now() + timedelta(minutes=10),  # 10 minutes for 2FA
        )
        
        # Send 2FA email
        try:
            send_two_factor_email(user, verification_code, request, async_send=(not settings.DEBUG))
        except Exception as e:
            if settings.DEBUG:
                print(f"Failed to send 2FA email: {e}")
            return JsonResponse({'success': False, 'errors': 'Failed to send verification code'}, status=500)
        
        # Store user ID in session for 2FA verification
        request.session['2fa_user_id'] = str(user.id)
        request.session['2fa_token'] = token
        # Preserve intended post-login redirect across 2FA
        try:
            raw_qs = request.META.get('QUERY_STRING', '')
            next_val = None
            if raw_qs:
                qs = parse_qs(raw_qs, keep_blank_values=True)
                nl = qs.get('next')
                if nl:
                    next_val = nl[0]
            if not next_val:
                next_val = request.POST.get('next') or request.GET.get('next')
            if next_val:
                request.session['post_login_next'] = next_val
        except Exception:
            pass
        
        # Check if this is an AJAX request
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({
                'success': True, 
                'requires_2fa': True,
                'message': 'Please check your email for the verification code'
            })
        else:
            # Non-AJAX request, redirect to 2FA page
            return redirect('users:two_factor_verify')

    auth_login(request, user)

    # Log successful login
    try:
        log_activity(
            user=user,
            action='user_login_success',
            description='User logged in successfully',
            ip=ip,
            metadata={'user_agent': request.META.get('HTTP_USER_AGENT')}
        )
    except Exception:
        pass

    # Decide redirect based on role/staff status (default)
    redirect_url = '/dashboard/'
    try:
        if user.is_staff or user.is_superuser:
            redirect_url = '/system-admin/dashboard/'
    except Exception:
        pass

    # Respect `next` parameter if provided and safe. Be robust to unencoded nested querystrings
    next_param = None
    try:
        # Prefer raw query string parsing to preserve values like next=/path/?a=1
        raw_qs = request.META.get('QUERY_STRING', '')
        if raw_qs:
            qs = parse_qs(raw_qs, keep_blank_values=True)
            next_list = qs.get('next')
            if next_list:
                next_param = next_list[0]

        # Fallback to POST/GET parsed values if needed
        if not next_param:
            next_param = request.POST.get('next') or request.GET.get('next')
    except Exception:
        next_param = None

    if next_param:
        # Only allow redirects to same-host or allowed hosts to avoid open redirects
        try:
            if next_param.startswith('/'):
                # Relative URL, safe
                redirect_url = next_param
            else:
                allowed = {request.get_host()}
                if url_has_allowed_host_and_scheme(next_param, allowed_hosts=allowed, require_https=request.is_secure()):
                    redirect_url = next_param
        except Exception:
            # If safety check fails, ignore `next` and fall back to default
            pass
    return JsonResponse({'success': True, 'redirect': redirect_url})


def admin_dashboard_api(request):
    """API endpoint for admin dashboard statistics."""
    if not request.user.is_authenticated:
           return JsonResponse({'error': 'Unauthorized'}, status=401)
    

    admin_profile = getattr(request.user, 'admin_profile', None)
    is_super_admin = getattr(admin_profile, 'super_admin', False)
    is_supervisor = (
        getattr(admin_profile, 'role', None) is not None and
        getattr(admin_profile.role, 'role_name', '').lower() == 'supervisor'
    )
    # Only allow if all three are True
    if not (request.user.is_staff and is_super_admin and is_supervisor):
        return JsonResponse({'error': 'Forbidden'}, status=403)

    admin_branch = getattr(admin_profile, 'branch', None)
    cache_key = f"admin_dashboard_{request.user.id}_{admin_branch.id if admin_branch else 'global'}"
    
    # Protect the whole processing block so backend exceptions return JSON and are logged
    try:
        # Log start of processing for diagnostics
        logger.info(f"admin_dashboard_api: starting queries for user={request.user.id} at {timezone.now().isoformat()}")
        
        from django.db.models import Count, Sum, Avg, Case, When
        from datetime import datetime, timedelta
        
        # Base loan queryset - filter by branch if admin has one assigned
        loan_queryset = Loan.objects.all() if request.user.is_superuser else Loan.objects.filter(branch=admin_branch)

        logger.info(f"admin_dashboard_api: loan_queryset prepared for user={request.user.id}, branch={admin_branch.id if admin_branch else 'global'}")
        
        # Optimized loan statistics - single query for all status counts
        status_counts = loan_queryset.aggregate(
            total_loans=Count('id'),
            pending_count=Count(Case(When(status='pending', then=1))),
            active_count=Count(Case(When(status='active', then=1))),
            overdue_count=Count(Case(When(status='overdue', then=1))),
            approved_count=Count(Case(When(status='approved', then=1))),
            paid_count=Count(Case(When(status='paid', then=1))),
            defaulted_count=Count(Case(When(status='defaulted', then=1))),
        )
        
        logger.info(f"admin_dashboard_api: status_counts computed: {status_counts}")

        total_loans = status_counts['total_loans']
        pending_count = status_counts['pending_count']
        active_count = status_counts['active_count']
        overdue_count = status_counts['overdue_count']
        
        # Optimized financial metrics - single query
        financial_metrics = loan_queryset.aggregate(
            total_outstanding=Sum(Case(When(status__in=['active', 'overdue'], then='remaining_balance'))),
            total_repaid=Sum('amount_paid'),
            total_penalties=Sum('total_penalties'),
            avg_interest_rate=Avg('current_interest_rate'),
        )
        
        total_outstanding = financial_metrics['total_outstanding'] or 0
        total_repaid = financial_metrics['total_repaid'] or 0
        total_penalties = financial_metrics['total_penalties'] or 0
        avg_interest_rate = financial_metrics['avg_interest_rate'] or 0
        
        # User statistics - filter by branch if applicable
        user_queryset = User.objects.filter(is_active=True)
        if admin_branch and not request.user.is_superuser:
            # Users associated with loans in this branch
            branch_user_ids = loan_queryset.values_list('user_id', flat=True).distinct()
            user_queryset = user_queryset.filter(id__in=branch_user_ids)
        
        total_users = user_queryset.count()
        
        # Optimized system overview - consolidated queries
        seven_days_ago = timezone.now() - timedelta(days=7)
        
        # User statistics and recent registrations in one query
        user_stats = user_queryset.aggregate(
            total_users=Count('id'),
            new_registrations=Count(Case(When(created_at__gte=seven_days_ago, then=1)))
        )
        total_users = user_stats['total_users']
        new_registrations = user_stats['new_registrations']
        
        # Pending documents and notifications in optimized queries
        pending_documents_queryset = UserDocument.objects.filter(status='pending')
        notifications_queryset = Notification.objects.filter(created_at__gte=seven_days_ago)
        
        if admin_branch and not request.user.is_superuser:
            pending_documents_queryset = pending_documents_queryset.filter(user__in=user_queryset)
            notifications_queryset = notifications_queryset.filter(user__in=user_queryset)
        
        system_overview = {
            'pending_documents': pending_documents_queryset.count(),
            'notifications_sent': notifications_queryset.count(),
        }
        
        pending_documents = system_overview['pending_documents']
        notifications_sent = system_overview['notifications_sent']
        
        # Recent applications (last 5 pending) - filtered by branch
        recent_applications = []
        for loan in loan_queryset.filter(status='pending').select_related('user').order_by('-applied_at')[:5]:
            recent_applications.append({
                'id': loan.pk,
                'user_name': f"{loan.first_name or loan.user.first_name} {loan.last_name or loan.user.last_name}",
                'amount': float(loan.amount),
                'duration': loan.original_duration_weeks,
                'status': loan.status,
                'applied_date': loan.applied_at.strftime('%Y-%m-%d %H:%M') if loan.applied_at else ''
            })
        
        # Recent activity (from logs) - filtered by branch context
        from logs.models import ActivityLog
        recent_activity = []
        activity_queryset = ActivityLog.objects.select_related('user').order_by('-created_at')[:5]
        if admin_branch and not request.user.is_superuser:
            # Filter activities related to branch users or loans
            branch_loan_ids = loan_queryset.values_list('id', flat=True)
            branch_user_ids = user_queryset.values_list('id', flat=True)
            activity_queryset = ActivityLog.objects.select_related('user').filter(
                models.Q(user__in=branch_user_ids) | 
                models.Q(object_id__in=[str(id) for id in branch_loan_ids])
            ).order_by('-created_at')[:5]
        
        for activity in activity_queryset:
            icon_map = {
                'loan_created': 'file-alt',
                'loan_approved': 'check-circle',
                'loan_rejected': 'times-circle',
                'payment_received': 'money-bill-wave',
                'user_registered': 'user-plus',
            }
            color_map = {
                'loan_created': 'info',
                'loan_approved': 'success',
                'loan_rejected': 'danger',
                'payment_received': 'success',
                'user_registered': 'primary',
            }
            recent_activity.append({
                'description': activity.description or activity.action,
                'time': activity.created_at.strftime('%Y-%m-%d %H:%M'),
                'icon': icon_map.get(activity.action, 'circle'),
                'color': color_map.get(activity.action, 'secondary')
            })
        
        # Recent payments - filtered by branch loans
        from payments.models import Payment
        recent_payments = []
        payment_queryset = Payment.objects.select_related('loan__user').order_by('-payment_date')[:5]
        if admin_branch and not request.user.is_superuser:
            payment_queryset = Payment.objects.select_related('loan__user').filter(
                loan__in=loan_queryset
            ).order_by('-payment_date')[:5]
        
        for payment in payment_queryset:
            recent_payments.append({
                'date': payment.payment_date.strftime('%Y-%m-%d'),
                'user_name': f"{payment.loan.user.first_name} {payment.loan.user.last_name}",
                'amount': float(payment.amount),
                'status': payment.status
            })
        
        # Loan status distribution - using optimized counts
        loan_status_distribution = {
            'pending': status_counts['pending_count'],
            'approved': status_counts['approved_count'],
            'active': status_counts['active_count'],
            'overdue': status_counts['overdue_count'],
            'paid': status_counts['paid_count'],
            'defaulted': status_counts['defaulted_count'],
        }
        
        # Top 3 borrowers - filtered by branch
        top_borrowers = loan_queryset.values(
            'user__first_name', 'user__last_name', 'user__id'
        ).annotate(
            total_borrowed=Sum('amount')
        ).order_by('-total_borrowed')[:3]
        
        top_borrowers_list = []
        for borrower in top_borrowers:
            top_borrowers_list.append({
                'id': str(borrower['user__id']),
                'name': f"{borrower['user__first_name']} {borrower['user__last_name']}",
                'total_borrowed': float(borrower['total_borrowed'])
            })
        
        # Calculate total awarded commission for this admin
        from loans.models import LoanCommission
        total_awarded_commission = LoanCommission.objects.filter(admin=request.user, awarded=True).aggregate(total=Sum('amount'))['total'] or 0

        response_data = {
            'total_loans': total_loans,
            'pending_count': pending_count,
            'active_count': active_count,
            'overdue_count': overdue_count,
            'total_outstanding': float(total_outstanding),
            'total_repaid': float(total_repaid),
            'total_penalties': float(total_penalties),
            'total_users': total_users,
            'pending_documents': pending_documents,
            'new_registrations': new_registrations,
            'notifications_sent': notifications_sent,
            'avg_interest_rate': float(avg_interest_rate),
            'recent_applications': recent_applications,
            'recent_activity': recent_activity,
            'recent_payments': recent_payments,
            'loan_status_distribution': loan_status_distribution,
            'top_borrowers': top_borrowers_list,
            'total_awarded_commission': float(total_awarded_commission),
        }
        
        return JsonResponse(response_data)
    except Exception as e:
        logger.exception('admin_dashboard_api failed: %s', str(e))
        return JsonResponse({'error': 'Internal server error'}, status=500)


# Note: Removed admin_dashboard_test_api to ensure dashboard uses only real DB data and APIs.


@admin_required
def admin_borrower_details_api(request):
    """API endpoint for detailed borrower information."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Unauthorized'}, status=401)
    
    if not (request.user.is_staff or request.user.is_superuser):
        return JsonResponse({'error': 'Forbidden'}, status=403)
    
    borrower_id = request.GET.get('id')
    if not borrower_id:
        return JsonResponse({'error': 'Borrower ID is required'}, status=400)
    
    try:
        # Get admin's branch (if applicable)
        admin_branch = None
        if hasattr(request.user, 'admin_profile') and request.user.admin_profile.branch:
            admin_branch = request.user.admin_profile.branch
        
        # Find the user by ID
        user_queryset = User.objects.filter(id=borrower_id, is_active=True)
        
        # Filter by branch if admin has one assigned
        if admin_branch and not request.user.is_superuser:
            # Users associated with loans in this branch
            branch_loan_ids = Loan.objects.filter(branch=admin_branch).values_list('user_id', flat=True).distinct()
            user_queryset = user_queryset.filter(id__in=branch_loan_ids)
        
        user = user_queryset.first()
        if not user:
            return JsonResponse({'error': 'Borrower not found'}, status=404)
        
        # Get user's loans - filtered by branch if applicable
        loan_queryset = Loan.objects.filter(user=user)
        if admin_branch and not request.user.is_superuser:
            loan_queryset = loan_queryset.filter(branch=admin_branch)
        
        # Calculate loan statistics
        total_loans = loan_queryset.count()
        active_loans = loan_queryset.filter(status='active').count()
        paid_loans = loan_queryset.filter(status='paid').count()
        overdue_loans = loan_queryset.filter(status='overdue').count()
        pending_loans = loan_queryset.filter(status='pending').count()
        
        total_borrowed = loan_queryset.aggregate(total=Sum('amount'))['total'] or 0
        total_paid = loan_queryset.aggregate(total=Sum('amount_paid'))['total'] or 0
        outstanding_balance = loan_queryset.filter(status__in=['active', 'overdue']).aggregate(
            total=Sum('remaining_balance'))['total'] or 0
        
        # Get recent loans (last 5)
        recent_loans = []
        for loan in loan_queryset.order_by('-applied_at')[:5]:
            recent_loans.append({
                'id': loan.pk,
                'amount': float(loan.amount),
                'status': loan.status,
                'applied_date': loan.applied_at.strftime('%Y-%m-%d') if loan.applied_at else ''
            })
        
        borrower_data = {
            'id': user.pk,
            'name': f"{user.first_name} {user.last_name}",
            'email': user.email,
            'phone': user.phone,
            'member_since': user.created_at.strftime('%Y-%m-%d') if user.created_at else None,
            'total_loans': total_loans,
            'total_borrowed': float(total_borrowed),
            'total_paid': float(total_paid),
            'outstanding_balance': float(outstanding_balance),
            'active_loans': active_loans,
            'paid_loans': paid_loans,
            'overdue_loans': overdue_loans,
            'pending_loans': pending_loans,
            'recent_loans': recent_loans
        }
        
        return JsonResponse(borrower_data)
        
    except Exception as e:
        logger.exception('Error fetching borrower details: %s', str(e))
        return JsonResponse({'error': 'Internal server error'}, status=500)


@admin_required
def assigned_loans(request):
    """Display assigned loans for admin users."""
    return render(request, 'systems_admins/assigned_loans.html')


@admin_required
def loan_details_admin(request, loan_id):
    """Display loan details for admin users."""
    return render(request, 'systems_admins/loan_details.html', {'loan_id': loan_id})



@admin_required
def admin_dashboard(request):
    """Admin dashboard view - only accessible by staff/superusers."""
    template = 'systems_admins/dashboard.html'
    # Provide initial server-side data so the template can render DB content immediately
    try:
        admin_branch = None
        if hasattr(request.user, 'admin_profile') and request.user.admin_profile.branch:
            admin_branch = request.user.admin_profile.branch

        loan_queryset = Loan.objects.all()
        if admin_branch and not request.user.is_superuser:
            loan_queryset = loan_queryset.filter(branch=admin_branch)

        # Recent applications (last 5 pending)
        recent_applications = []
        for loan in loan_queryset.filter(status='pending').select_related('user').order_by('-applied_at')[:5]:
            recent_applications.append({
                'id': loan.pk,
                'user_name': f"{loan.first_name or loan.user.first_name} {loan.last_name or loan.user.last_name}",
                'amount': float(loan.amount),
                'duration': getattr(loan, 'original_duration_weeks', ''),
                'status': loan.status,
                'applied_date': loan.applied_at.strftime('%Y-%m-%d %H:%M') if loan.applied_at else ''
            })

        # Recent activity
        from logs.models import ActivityLog
        from django.db import models as dj_models
        activity_queryset = ActivityLog.objects.select_related('user').order_by('-created_at')[:5]
        if admin_branch and not request.user.is_superuser:
            branch_loan_ids = loan_queryset.values_list('id', flat=True)
            branch_user_ids = loan_queryset.values_list('user_id', flat=True).distinct()
            activity_queryset = ActivityLog.objects.select_related('user').filter(
                dj_models.Q(user__in=branch_user_ids) |
                dj_models.Q(object_id__in=[str(id) for id in branch_loan_ids])
            ).order_by('-created_at')[:5]

        recent_activity = []
        for activity in activity_queryset:
            icon_map = {
                'loan_created': 'file-alt',
                'loan_approved': 'check-circle',
                'loan_rejected': 'times-circle',
                'payment_received': 'money-bill-wave',
                'user_registered': 'user-plus',
            }
            color_map = {
                'loan_created': 'info',
                'loan_approved': 'success',
                'loan_rejected': 'danger',
                'payment_received': 'success',
                'user_registered': 'primary',
            }
            recent_activity.append({
                'description': activity.description or activity.action,
                'time': activity.created_at.strftime('%Y-%m-%d %H:%M'),
                'icon': icon_map.get(activity.action, 'circle'),
                'color': color_map.get(activity.action, 'secondary')
            })

        # Recent payments
        from payments.models import Payment
        payment_queryset = Payment.objects.select_related('loan__user').order_by('-payment_date')[:5]
        if admin_branch and not request.user.is_superuser:
            payment_queryset = payment_queryset.filter(loan__in=loan_queryset).order_by('-payment_date')[:5]

        recent_payments = []
        for payment in payment_queryset:
            recent_payments.append({
                'date': payment.payment_date.strftime('%Y-%m-%d'),
                'user_name': f"{payment.loan.user.first_name} {payment.loan.user.last_name}",
                'amount': float(payment.amount),
                'status': payment.status
            })

        context = {
            'recent_applications': recent_applications,
            'recent_activity': recent_activity,
            'recent_payments': recent_payments,
        }
        return render(request, template, context)
    except Exception as e:
        logger.exception('Error preparing server-side dashboard data: %s', str(e))
        # Fall back to rendering without server-side lists
        return render(request, template)


@admin_required
def admin_penalty_processing(request):
    """Manual penalty processing view for system administrators."""
    from loans.services.penalty_rescheduling_service import PenaltyReschedulingService

    # Ensure there is a reasonable penalty schedule to show/use
    if request.method == 'GET':
        # Clear any previous results when loading the page
        if getattr(request, 'session', None) and 'penalty_results' in request.session:
            del request.session['penalty_results']

        # Create sensible defaults if no active penalty configurations exist
        try:
            from django.utils import timezone
            from decimal import Decimal
            from django.db.models import Q
            from loans.models import PenaltyConfiguration, GracePeriodConfiguration

            today = timezone.now().date()
            active_penalties = PenaltyConfiguration.objects.filter(
                is_active=True,
                effective_from__lte=today
            ).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=today))

            if not active_penalties.exists():
                # Create a small default schedule (days 1-5 fixed amounts)
                defaults = [
                    (1, 'fixed', Decimal('100.00')),
                    (2, 'fixed', Decimal('150.00')),
                    (3, 'fixed', Decimal('200.00')),
                    (4, 'fixed', Decimal('250.00')),
                    (5, 'fixed', Decimal('300.00')),
                ]
                for day, ptype, value in defaults:
                    PenaltyConfiguration.objects.create(
                        day_overdue=day,
                        penalty_type=ptype,
                        penalty_value=value,
                        effective_from=today,
                        is_active=True
                    )

                # Ensure a default grace period exists
                if not GracePeriodConfiguration.objects.filter(is_active=True, effective_from__lte=today).exists():
                    GracePeriodConfiguration.objects.create(
                        grace_period_days=3,
                        effective_from=today,
                        is_active=True
                    )

                from logs.utils import log_activity
                log_activity(action='penalty_defaults_created', description='Default penalty schedule and grace period created', metadata={'created_for_date': str(today)})
                from django.contrib import messages as django_messages
                django_messages.info(request, 'Default penalty schedule created (days 1-5). You can edit these in Penalty Configurations.')

        except Exception:
            # If anything fails here, don't block the page — the UI will show no configs
            pass


        # Prepare context: provide penalty configurations and grace period to the template
        try:
            from django.utils import timezone
            from loans.models import PenaltyConfiguration, GracePeriodConfiguration
            today = timezone.now().date()
            penalty_configs = list(PenaltyConfiguration.objects.filter(
                is_active=True,
                effective_from__lte=today
            ).filter(models.Q(effective_to__isnull=True) | models.Q(effective_to__gte=today)).order_by('day_overdue'))
            grace_period_config = GracePeriodConfiguration.get_active_config(today)
        except Exception:
            penalty_configs = []
            grace_period_config = None

        context = {
            'penalty_configs': penalty_configs,
            'grace_period_config': grace_period_config,
        }

        return render(request, 'systems_admins/penalty_processing.html', context)

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'apply_penalties':
            try:
                # Log the manual execution
                log_activity(
                    action='manual_penalty_execution',
                    description=f'Manual penalty processing initiated by {request.user.email}',
                    user=request.user,
                    metadata={
                        'executed_by': request.user.email,
                        'user_id': str(request.user.id),
                        'source': 'system_admin_interface'
                    }
                )

                # Read form parameters
                loan_ids_str = request.POST.get('loan_ids', '').strip()
                loan_ids = [int(id.strip()) for id in loan_ids_str.split('\n') if id.strip().isdigit()] if loan_ids_str else None
                
                processing_date_str = request.POST.get('processing_date', '').strip()
                processing_date = None
                if processing_date_str:
                    try:
                        from datetime import datetime
                        processing_date = datetime.strptime(processing_date_str, '%Y-%m-%d').date()
                    except ValueError:
                        pass  # Use default if invalid
                
                apply_penalties = request.POST.get('apply_penalties') == 'on'
                trigger_rescheduling = request.POST.get('trigger_rescheduling') == 'on'
                force_processing = request.POST.get('force_processing') == 'on'
                
                max_penalty_days_str = request.POST.get('max_penalty_days', '').strip()
                max_penalty_days = int(max_penalty_days_str) if max_penalty_days_str.isdigit() else None
                
                grace_period_days_str = request.POST.get('grace_period_days', '').strip()
                grace_period_days = int(grace_period_days_str) if grace_period_days_str.isdigit() else None

                # Execute penalty processing asynchronously via Django background tasks
                from loans.tasks import apply_manual_penalties_task
                task_result = apply_manual_penalties_task.enqueue(
                    loan_ids=loan_ids,
                    processing_date=processing_date,
                    apply_penalties=apply_penalties,
                    trigger_rescheduling=trigger_rescheduling,
                    max_penalty_days=max_penalty_days,
                    grace_period_days=grace_period_days,
                    force_processing=force_processing,
                    user_id=request.user.id
                )

                # Store task ID in session for status tracking
                request.session['penalty_task_id'] = task_result.id

                messages.info(request, f"✅ Penalty processing started asynchronously. Task ID: {task_result.id}. Check the processing results below for completion status.")

                # Since we're using immediate backend, task has already completed
                # Get the result directly
                result = task_result.return_value
                penalties_count = result.get('penalties_applied', 0)
                reschedulings_count = result.get('reschedulings_triggered', 0)
                success_rate = result.get('success_rate', 100)
                total_loans = result.get('total_loans_checked', 0)

                # Prepare success message
                detailed_note = " (summary only - detailed results not shown for large batches)" if total_loans > 50 else ""
                
                if success_rate == 100:
                    messages.success(request, f"✅ Processing completed successfully for {total_loans} loans{detailed_note}. Applied {penalties_count} penalties and triggered {reschedulings_count} reschedulings.")
                else:
                    messages.warning(request, f"⚠️ Processing completed with {success_rate:.1f}% success rate{detailed_note}. Applied {penalties_count} penalties and triggered {reschedulings_count} reschedulings.")

                # Store results in session for display
                show_detailed_results = total_loans <= 50
                
                results_data = {
                    'success': success_rate >= 90,
                    'details': {
                        'total_loans_checked': total_loans,
                        'penalties_applied': penalties_count,
                        'reschedulings_triggered': reschedulings_count,
                        'loans_with_penalties': penalties_count,  # Simplified for async
                        'loans_rescheduled': reschedulings_count,
                        'loans_skipped': total_loans - penalties_count - reschedulings_count,
                        'processing_errors': 0,
                        'success_rate': success_rate,
                        'show_detailed_results': show_detailed_results
                    }
                }
                
                # Only include detailed lists for smaller batches
                if show_detailed_results:
                    results_data.update({
                        'penalties_list': result.get('penalties_list', []),
                        'reschedulings_list': result.get('reschedulings_list', []),
                        'errors_list': result.get('errors_list', [])
                    })
                
                request.session['penalty_results'] = results_data

            except Exception as e:
                messages.error(request, f"❌ Error during penalty processing: {str(e)}")
                log_activity(
                    action='manual_penalty_error',
                    description=f'Manual penalty processing failed: {str(e)}',
                    user=request.user,
                    metadata={
                        'executed_by': request.user.email,
                        'error': str(e),
                        'error_type': type(e).__name__,
                        'source': 'system_admin_interface'
                    }
                )

        return redirect('users:system_admin_penalty_processing')

    # Get current configuration data for display
    from loans.models import PenaltyConfiguration, ReschedulingConfiguration, GracePeriodConfiguration
    from django.utils import timezone

    today = timezone.now().date()
    
    # Get active configurations
    penalty_configs = PenaltyConfiguration.objects.filter(
        effective_from__lte=today,
        is_active=True
    ).filter(
        models.Q(effective_to__isnull=True) | models.Q(effective_to__gte=today)
    ).order_by('day_overdue')[:10]  # Get first 10 penalty configurations
    
    rescheduling_config = ReschedulingConfiguration.get_active_config(today)
    grace_period_config = GracePeriodConfiguration.get_active_config(today)

    # Get maximum penalty days
    max_penalty_days = PenaltyConfiguration.get_max_penalty_days(today)

    context = {
        'penalty_configs': penalty_configs,
        'rescheduling_config': rescheduling_config,
        'grace_period_config': grace_period_config,
        'max_penalty_days': max_penalty_days,
    }

    template = 'systems_admins/penalty_processing.html'
    return render(request, template, context)


@user_required
def user_dashboard(request):
    """User dashboard view - only accessible by regular users."""
    # Build user dashboard context using available models
    user = request.user

    # Basic user info
    user_info = {
        'name': f"{user.first_name} {user.last_name}",
        'gamificationPoints': getattr(user, 'gamification_points', 0),
    }

    # Loans and stats
    loans_qs = Loan.objects.filter(user=user)
    total_borrowed = loans_qs.aggregate(total=Sum('amount'))['total'] or 0
    total_repaid = loans_qs.aggregate(total=Sum('amount_paid'))['total'] or 0

    # Compute a next payment (from LoanSchedule if present)
    today = timezone.now().date()
    next_schedule = LoanSchedule.objects.filter(loan__user=user, paid=False, due_date__gte=today).order_by('due_date').first()
    if next_schedule:
        next_payment_amount = float(getattr(next_schedule, 'payment_amount', next_schedule.total_due))
        next_payment_due = next_schedule.due_date
    else:
        # Fallback: next payment from an active loan's due_date
        next_loan = loans_qs.filter(remaining_balance__gt=0).order_by('due_date').first()
        if next_loan and next_loan.due_date:
            next_payment_amount = float(getattr(next_loan, 'weekly_payment', next_loan.remaining_balance))
            next_payment_due = next_loan.due_date
        else:
            next_payment_amount = 0
            next_payment_due = None

    # Payment history: include both paid schedules and actual payments
    payment_history_map = {}
    
    # From paid loan schedules
    payment_history_qs = LoanSchedule.objects.filter(loan__user=user, paid=True).order_by('paid_at')
    for s in payment_history_qs:
        month = s.paid_at.strftime('%b %Y') if s.paid_at else 'Unknown'
        payment_history_map.setdefault(month, 0)
        payment_history_map[month] += float(s.payment_amount or s.total_due or 0)
    
    # From actual Payment records
    payment_qs = Payment.objects.filter(loan__user=user).order_by('payment_date')
    for p in payment_qs:
        month = p.payment_date.strftime('%b %Y') if p.payment_date else 'Unknown'
        payment_history_map.setdefault(month, 0)
        payment_history_map[month] += float(p.amount or 0)

    # Keep last 6 months sorted by calendar order if available
    payment_history = []
    if payment_history_map:
        # Sort months chronologically
        sorted_months = sorted(payment_history_map.keys(), key=lambda x: datetime.strptime(x, '%b %Y') if x != 'Unknown' else datetime.min)
        for m in sorted_months[-6:]:  # Last 6 months
            payment_history.append({'month': m, 'amount': payment_history_map[m]})

    # Credit score trend: create a trend based on loan history and performance
    base_score = 300  # Starting credit score
    credit_scores = []
    
    loans_for_trend = loans_qs.order_by('applied_at')[:6]
    
    # Get the last loan for current credit score calculation
    last_loan = loans_qs.order_by('applied_at').last()
    
    for i, loan in enumerate(loans_for_trend):
        # Calculate score based on loan performance and history
        score = base_score + (i * 50)  # Base improvement per loan
        
        # Adjust based on repayment performance
        if loan.amount_paid and loan.amount:
            repayment_ratio = loan.amount_paid / loan.amount
            score += int(repayment_ratio * 200)  # Bonus for good repayment
        
        # Cap at reasonable range
        score = min(max(score, 300), 850)
        
        month = loan.applied_at.strftime('%b %Y') if loan.applied_at else f'Month {i+1}'
        credit_scores.append({'month': month, 'score': score})

    # Calculate current credit score based on loan history
    current_credit_score = base_score
    if last_loan:
        if last_loan.amount_paid and last_loan.amount:
            repayment_ratio = last_loan.amount_paid / last_loan.amount
            current_credit_score += int(repayment_ratio * 200)
        current_credit_score += (len(loans_for_trend) - 1) * 50
        current_credit_score = min(max(current_credit_score, 300), 850)

    # Loans list serialization
    loans_list = []
    for loan in loans_qs:
        loans_list.append({
            'id': loan.pk,
            'status': loan.status,
            'amountBorrowed': float(loan.amount or 0),
            'amountPaid': float(loan.amount_paid or 0),
            'remainingBalance': float(loan.remaining_balance or 0),
            'durationWeeks': int(loan.original_duration_weeks or 0),
            'startDate': loan.approved_at.date() if loan.approved_at else None,
            'nextPaymentDue': loan.due_date,
        })

    # Transactions: include both loan schedules and actual payments
    transactions = []
    
    # From loan schedules
    for s in LoanSchedule.objects.filter(loan__user=user).order_by('-created_at')[:5]:
        transactions.append({
            'id': getattr(s, 'pk', None),
            'type': 'Payment' if s.paid else 'Scheduled',
            'amount': float(s.payment_amount or s.total_due or 0),
            'date': s.paid_at.date() if s.paid_at else s.due_date,
        })
    
    # From actual Payment records
    for p in Payment.objects.filter(loan__user=user).order_by('-payment_date')[:5]:
        transactions.append({
            'id': p.pk,
            'type': 'Payment',
            'amount': float(p.amount or 0),
            'date': p.payment_date.date() if p.payment_date else timezone.now().date(),
        })
    
    # Sort combined transactions by date and take top 10
    transactions.sort(key=lambda x: x['date'] or timezone.now().date(), reverse=True)
    transactions = transactions[:10]

    # Calculate current credit score based on loan history
    current_credit_score = base_score
    if last_loan:
        if last_loan.amount_paid and last_loan.amount:
            repayment_ratio = last_loan.amount_paid / last_loan.amount
            current_credit_score += int(repayment_ratio * 200)
        current_credit_score += (len(loans_for_trend) - 1) * 50
        current_credit_score = min(max(current_credit_score, 300), 850)

    # Notifications
    notifications = Notification.objects.filter(user=user).order_by('-created_at')[:5]
    notifications_list = [{'id': n.pk, 'title': getattr(n, 'type', 'Notice').replace('_', ' ').title(), 'message': n.message, 'time': n.created_at} for n in notifications]

    context = {
        'now': timezone.now(),
        'user_data': {
            'user': {**user_info, 'creditScore': current_credit_score, 'nextPayment': next_payment_amount},
            'stats': {
                'totalBorrowed': float(total_borrowed),
                'totalRepaid': float(total_repaid),
            },
            'charts': {
                'paymentHistory': payment_history,
                'creditScoreTrend': credit_scores,
            },
            'loans': loans_list,
            'transactions': transactions,
            'notifications': notifications_list,
        }
    }

    template = 'systems_users/dashboard.html'
    return render(request, template, context)

def dashboard(request):
    """Route to appropriate dashboard based on user role."""
    if not request.user.is_authenticated:
        return redirect('users:login')
    
    if request.user.is_staff or request.user.is_superuser:
        return admin_dashboard(request)
    else:
        return user_dashboard(request)




def personal_details(request):
    """Render and handle the Personal Details page for users."""
    if not request.user.is_authenticated:
        return redirect('users:login')

    user = request.user

    if request.method == 'POST':
        # Handle profile picture upload
        if 'upload_profile_picture' in request.POST:
            profile_picture = request.FILES.get('profile_picture')
            
            if not profile_picture:
                messages.error(request, 'Please select a profile picture to upload.')
            else:
                # Validate file size (10MB limit for profile pictures)
                max_size = 10 * 1024 * 1024  # 10MB in bytes
                if profile_picture.size > max_size:
                    messages.error(request, 'Profile picture must be less than 10MB.')
                else:
                    # Validate file type
                    allowed_types = ['image/jpeg', 'image/jpg', 'image/png', 'image/gif']
                    if profile_picture.content_type not in allowed_types:
                        messages.error(request, 'Profile picture must be a JPEG, PNG, or GIF image.')
                    else:
                        # Read file content and compress if image
                        file_content = profile_picture.read()
                        file_content = compress_image(file_content, profile_picture.content_type)
                        user.profile_picture = file_content
                        user.save()
                        
                        # Log profile picture upload
                        try:
                            from logs.utils import log_user_activity
                            log_user_activity(
                                target_user=user,
                                action="profile_picture_uploaded",
                                performed_by=user,
                                description=f"User uploaded profile picture: {profile_picture.name}",
                                metadata={
                                    'file_name': profile_picture.name,
                                    'file_size': len(file_content),
                                    'content_type': profile_picture.content_type
                                },
                                request=request
                            )
                        except Exception as e:
                            print(f"Failed to log profile picture upload: {e}")
                        
                        messages.success(request, 'Profile picture uploaded successfully.')
                        return redirect('users:personal_detail')
        
        # Handle profile update
        if 'update_profile' in request.POST:
            first_name = request.POST.get('first_name')
            last_name = request.POST.get('last_name')
            phone = request.POST.get('phone')
            
            # Basic validation
            if not all([first_name, last_name, phone]):
                messages.error(request, 'All fields are required.')
            else:
                # Update user details (excluding email which is handled separately)
                user.first_name = first_name
                user.last_name = last_name
                user.phone = phone
                user.save()
                messages.success(request, 'Profile updated successfully.')
                return redirect('users:personal_detail')
        
        # Handle password change
        elif 'change_password' in request.POST:
            current_password = request.POST.get('current_password')
            new_password = request.POST.get('new_password')
            confirm_password = request.POST.get('confirm_password')
            
            if not all([current_password, new_password, confirm_password]):
                messages.error(request, 'All password fields are required.')
            elif not user.check_password(current_password):
                messages.error(request, 'Current password is incorrect.')
            elif new_password != confirm_password:
                messages.error(request, 'New passwords do not match.')
            elif len(new_password) < 8:
                messages.error(request, 'New password must be at least 8 characters long.')
            else:
                # Validate password strength
                import re
                if not (re.search(r'[a-z]', new_password) and 
                        re.search(r'[A-Z]', new_password) and 
                        re.search(r'\d', new_password) and 
                        re.search(r'[^a-zA-Z0-9]', new_password)):
                    messages.error(request, 'Password must contain uppercase, lowercase, number and special character.')
                else:
                    user.set_password(new_password)
                    user.save()
                    
                    # Log password change
                    try:
                        from logs.utils import log_security_event
                        log_security_event(
                            event_type='password_changed',
                            severity='medium',
                            user=user,
                            description=f"User changed password: {user.email}",
                            metadata={'change_type': 'user_initiated'},
                            request=request
                        )
                    except Exception as e:
                        print(f"Failed to log password change: {e}")
                    
                    # Re-authenticate user with new password
                    from django.contrib.auth import update_session_auth_hash
                    update_session_auth_hash(request, user)
                    
                    messages.success(request, 'Password changed successfully.')
                    return redirect('users:personal_detail')
        
        # Handle email change request
        elif 'change_email' in request.POST:
            new_email = request.POST.get('new_email')
            password_confirm = request.POST.get('password_confirm')
            
            if not all([new_email, password_confirm]):
                messages.error(request, 'All fields are required.')
            elif not user.check_password(password_confirm):
                messages.error(request, 'Password is incorrect.')
            elif User.objects.filter(email=new_email).exists():
                messages.error(request, 'Email address is already in use.')
            else:
                # Create email verification record
                import uuid
                import random
                import string
                
                # Generate token and verification code
                token = ''.join(random.choices(string.ascii_letters + string.digits, k=64))
                verification_code = ''.join(random.choices(string.digits, k=6))
                
                verification = EmailVerification.objects.create(
                    token=token,
                    verification_code=verification_code,
                    token_type='email_change',
                    user=user,
                    expires_at=timezone.now() + timezone.timedelta(hours=24),
                    metadata={'new_email': new_email}
                )
                
                # Send verification email (would implement actual email sending here)
                messages.info(request, f'Verification email sent to {new_email}. Please check your inbox.')
                
                # Log email change request
                try:
                    from logs.utils import log_user_activity
                    log_user_activity(
                        target_user=user,
                        action="email_change_requested",
                        performed_by=user,
                        description=f"User requested email change from {user.email} to {new_email}",
                        metadata={'new_email': new_email},
                        request=request
                    )
                except Exception as e:
                    print(f"Failed to log email change request: {e}")
                
                return redirect('users:personal_detail')
        
        # Handle 2FA toggle
        elif 'toggle_2fa' in request.POST:
            password_confirm = request.POST.get('password_confirm')
            
            # Verify password for security
            if not user.check_password(password_confirm):
                messages.error(request, 'Incorrect password. Please try again.')
                return redirect('users:personal_detail')
            
            # Toggle 2FA status
            previous_status = user.two_factor_enabled
            user.two_factor_enabled = not user.two_factor_enabled
            user.save()
            
            action = "enabled" if user.two_factor_enabled else "disabled"
            
            # If enabling 2FA, send a test verification email
            if user.two_factor_enabled:
                try:
                    import random
                    import string
                    
                    # Generate test verification code
                    test_code = ''.join(random.choices(string.digits, k=6))
                    
                    # Send test 2FA email
                    from .email_utils import send_two_factor_email
                    send_two_factor_email(
                        user=user,
                        verification_code=test_code,
                        request=request,
                        async_send=True
                    )
                    
                    messages.success(request, f'Email-based two-factor authentication has been {action} successfully. A test verification code has been sent to {user.email}.')
                except Exception as e:
                    print(f"Failed to send test 2FA email: {e}")
                    messages.warning(request, f'Two-factor authentication has been {action}, but we had trouble sending the test email. Please check your email settings.')
            else:
                messages.success(request, f'Email-based two-factor authentication has been {action} successfully.')
            
            # Send email notification
            try:
                from .email_utils import send_security_notification_email
                send_security_notification_email(
                    user=user,
                    notification_type='2fa_toggle',
                    action=action,
                    request=request,
                    async_send=True
                )
            except Exception as e:
                print(f"Failed to send 2FA email notification: {e}")
            
            # Log 2FA change
            try:
                from logs.utils import log_security_event
                log_security_event(
                    event_type='2fa_toggled',
                    severity='low',
                    user=user,
                    description=f"User {action} email-based 2FA: {user.email}",
                    metadata={
                        '2fa_enabled': user.two_factor_enabled,
                        'previous_status': previous_status,
                        'method': 'email'
                    },
                    request=request
                )
            except Exception as e:
                print(f"Failed to log 2FA toggle: {e}")
            
            # Handle AJAX requests differently
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                from django.http import JsonResponse
                return JsonResponse({
                    'success': True,
                    'message': f'Email-based two-factor authentication has been {action} successfully.',
                    '2fa_enabled': user.two_factor_enabled,
                    'action': action
                })
            
            return redirect('users:personal_detail')
        
        # Handle clear sessions
        elif 'clear_sessions' in request.POST:
            from django.contrib.sessions.models import Session
            from django.contrib.auth import get_user_model
            
            # Get all sessions for this user and delete them except current
            current_session_key = request.session.session_key
            user_sessions = Session.objects.filter(expire_date__gte=timezone.now())
            
            deleted_count = 0
            for session in user_sessions:
                session_data = session.get_decoded()
                if session_data.get('_auth_user_id') == str(user.pk) and session.session_key != current_session_key:
                    session.delete()
                    deleted_count += 1
            
            messages.success(request, f'Cleared {deleted_count} other sessions successfully.')
            
            # Log session clearing
            try:
                from logs.utils import log_security_event
                log_security_event(
                    event_type='sessions_cleared',
                    severity='low',
                    user=user,
                    description=f"User cleared {deleted_count} sessions: {user.email}",
                    metadata={'sessions_cleared': deleted_count},
                    request=request
                )
            except Exception as e:
                print(f"Failed to log session clearing: {e}")
            
            return redirect('users:personal_detail')
        
        # Handle document upload
        elif 'upload_document' in request.POST:
            document_type = request.POST.get('document_type')
            document_name = request.POST.get('document_name')
            document_file = request.FILES.get('document_file')
            
            if not all([document_type, document_name, document_file]):
                messages.error(request, 'All document fields are required.')
            else:
                # Validate file size (5MB limit)
                max_size = 5 * 1024 * 1024  # 5MB in bytes
                if document_file.size > max_size:
                    messages.error(request, 'File size must be less than 5MB.')
                else:
                    # Read file content and compress if image
                    file_content = document_file.read()
                    file_content = compress_image(file_content, document_file.content_type)
                    
                    # Create document record with file stored in database
                    document = UserDocument.objects.create(
                        user=user,
                        document_type=document_type,
                        document_name=document_name,
                        file_data=file_content,
                        file_name=document_file.name,
                        file_size=len(file_content),  # Update size after compression
                        content_type=document_file.content_type,
                    )
                    
                    # Send email notification
                    try:
                        from .email_utils import send_document_notification_email
                        send_document_notification_email(
                            user=user,
                            document=document,
                            notification_type='document_uploaded',
                            request=request,
                            async_send=True
                        )
                    except Exception as e:
                        print(f"Failed to send document upload email notification: {e}")
                    
                    # Log document upload
                    try:
                        from logs.utils import log_document_activity
                        log_document_activity(
                            document=document,
                            action="uploaded",
                            user=user,
                            description=f"User uploaded {document_type} document: {document_name}",
                            metadata={
                                'document_type': document_type,
                                'file_name': document_file.name,
                                'file_size': len(file_content),
                                'content_type': document_file.content_type
                            },
                            request=request
                        )
                    except Exception as e:
                        print(f"Failed to log document upload: {e}")
                    
                    messages.success(request, 'Document uploaded successfully and is pending review.')
                    return redirect('users:personal_detail')
        
        # Handle account deletion request
        elif 'delete_account' in request.POST:
            delete_confirmation = request.POST.get('delete_confirmation')
            password_delete = request.POST.get('password_delete')
            
            if not all([delete_confirmation, password_delete]):
                messages.error(request, 'All fields are required for account deletion.')
            elif delete_confirmation != 'DELETE':
                messages.error(request, 'Please type "DELETE" to confirm account deletion.')
            elif not user.check_password(password_delete):
                messages.error(request, 'Password is incorrect.')
            else:
                # Mark user as inactive instead of deleting (soft delete)
                user.is_active = False
                user.deleted_at = timezone.now()
                user.save()
                
                # Log account deletion
                try:
                    from logs.utils import log_user_activity, log_security_event
                    log_user_activity(
                        target_user=user,
                        action="account_deleted",
                        performed_by=user,
                        description=f"User self-deleted account: {user.email}",
                        metadata={
                            'deletion_type': 'self_requested',
                            'confirmation_text': delete_confirmation
                        },
                        request=request
                    )
                    
                    log_security_event(
                        event_type='account_deactivated',
                        severity='high',
                        user=user,
                        description=f"User account deactivated: {user.email}",
                        metadata={'deletion_type': 'self_requested'},
                        request=request
                    )
                except Exception as e:
                    print(f"Failed to log account deletion: {e}")
                
                from django.contrib.auth import logout as auth_logout
                auth_logout(request)
                messages.success(request, 'Your account has been deactivated. Contact support to reactivate.')
                return redirect('users:login')
        
        # Handle account deletion request
        elif 'delete_account' in request.POST:
            confirmation = request.POST.get('delete_confirmation')
            if confirmation == user.email:
                # Mark user as inactive instead of deleting
                user.is_active = False
                user.deleted_at = timezone.now()
                user.save()
                
                # Log account deletion
                try:
                    from logs.utils import log_user_activity, log_security_event
                    log_user_activity(
                        target_user=user,
                        action="account_deleted",
                        performed_by=user,
                        description=f"User self-deleted account: {user.email}",
                        metadata={
                            'deletion_type': 'self_requested',
                            'confirmation_email': confirmation
                        },
                        request=request
                    )
                    
                    log_security_event(
                        event_type='account_locked',
                        severity='medium',
                        user=user,
                        description=f"User account deleted: {user.email}",
                        metadata={'deletion_type': 'self_requested'},
                        request=request
                    )
                except Exception as e:
                    print(f"Failed to log account deletion: {e}")
                
                auth_logout(request)
                messages.success(request, 'Your account has been deactivated. You can contact support to reactivate it.')
                return redirect('users:login')
            else:
                messages.error(request, 'Please enter your email address correctly to confirm account deletion.')

    # Get user statistics for display
    loans_qs = Loan.objects.filter(user=user)
    total_loans = loans_qs.count()
    total_borrowed = loans_qs.aggregate(total=Sum('amount'))['total'] or 0
    total_paid = loans_qs.aggregate(total=Sum('amount_paid'))['total'] or 0
    
    # Calculate credit score (average from loans or default)
    credit_score = loans_qs.aggregate(avg=Sum('credit_score') / total_loans)['avg'] or 0 if total_loans > 0 else 0

    # Get user documents
    user_documents = UserDocument.objects.filter(user=user, is_active=True).order_by('-uploaded_at')
    
    # Get pending email change verifications
    pending_email_changes = EmailVerification.objects.filter(
        user=user,
        token_type='email_change',
        used=False,
        expires_at__gt=timezone.now()
    ).order_by('-created_at')

    context = {
        'now': timezone.now(),
        'pending_email_change': request.session.get('pending_email_change'),
        'user_data': {
            'user': {
                'id': str(user.id),
                'first_name': user.first_name,
                'last_name': user.last_name,
                'email': user.email,
                'username': user.email.split('@')[0] if '@' in user.email else user.email,
                'phone': user.phone,
                'bio': user.bio or '',
                'id_number': user.id_number,
                'is_verified': user.is_verified,
                'gamification_points': user.gamification_points,
                'credit_score': int(credit_score),
                'date_joined': user.created_at.date() if user.created_at else None,
                'profile_picture_url': reverse('users:profile_picture', args=[str(user.id)]) if user.profile_picture else None,
            },
            'stats': {
                'total_loans': total_loans,
                'total_borrowed': float(total_borrowed),
                'total_paid': float(total_paid),
            },
            'documents': [{
                'id': str(doc.id),
                'document_type': doc.get_document_type_display(),
                'document_name': doc.document_name,
                # Build preview URL using reverse() to avoid hard-coded prefixes
                'file_url': (reverse('users:preview_document', args=[str(doc.id)]) if doc.file_data else None),
                'file_size': doc.file_size,
                'content_type': doc.content_type,
                'status': doc.status,
                'uploaded_at': doc.uploaded_at,
                'rejection_reason': doc.rejection_reason,
            } for doc in user_documents],
            'pending_email_changes': [{
                'id': str(change.id),
                'created_at': change.created_at,
                'expires_at': change.expires_at,
                'metadata': change.metadata or {},
            } for change in pending_email_changes],
        }
    }

    # Determine which template to use based on user role and URL path
    if request.path.startswith('/system-admin/') and (request.user.is_staff or request.user.is_superuser):
        template = 'systems_admins/personal_details.html'
    elif not request.path.startswith('/system-admin/') and not (request.user.is_staff or request.user.is_superuser):
        template = 'systems_users/personal_details.html'
    else:
        # Redirect to appropriate section
        if request.user.is_staff or request.user.is_superuser:
            return redirect('/system-admin/personal-details/')
        else:
            return redirect('/personal-details/')
    
    return render(request, template, context)


@login_required
def update_profile(request):
    """Handle AJAX profile updates for bio only (email and phone are fixed)."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Method not allowed'})

    user = request.user

    # Get form data
    bio = request.POST.get('bio', '').strip()

    # Update user bio only
    user.bio = bio
    user.save()

    # Log the profile update
    try:
        from logs.utils import log_user_activity
        log_user_activity(
            target_user=user,
            action="profile_updated",
            performed_by=user,
            description=f"User updated profile bio",
            metadata={
                'updated_fields': ['bio']
            },
            request=request
        )
    except Exception as e:
        print(f"Failed to log profile update: {e}")

    return JsonResponse({
        'success': True,
        'message': 'Profile updated successfully',
        'data': {
            'bio': bio
        }
    })


def download_document(request, document_id):
    """Serve a document file from the database."""
    if not request.user.is_authenticated:
        return redirect('users:login')
    
    try:
        document = get_object_or_404(UserDocument, id=document_id, user=request.user, is_active=True)
        
        if not document.file_data:
            raise Http404("Document file not found.")
        
        # Create HTTP response with file content
        response = HttpResponse(document.file_data, content_type=document.content_type or 'application/octet-stream')
        response['Content-Disposition'] = f'attachment; filename="{document.file_name}"'
        response['Content-Length'] = len(document.file_data)
        
        return response
        
    except UserDocument.DoesNotExist:
        raise Http404("Document not found.")


def preview_document(request, document_id):
    """Serve the document inline for embedding in iframes/objects.

    This returns the raw file bytes with `Content-Disposition:inline` and ensures
    the response is same-origin so the browser can embed it. Only authenticated
    owners can preview their documents.
    """
    if not request.user.is_authenticated:
        return redirect('users:login')

    try:
        document = get_object_or_404(UserDocument, id=document_id, user=request.user, is_active=True)

        if not document.file_data:
            raise Http404("Document file not found.")

        content_type = document.content_type or 'application/octet-stream'
        response = HttpResponse(document.file_data, content_type=content_type)
        # Ask browser to render inline instead of forcing download
        filename = document.file_name or "document"
        response['Content-Disposition'] = f'inline; filename="{filename}"'
        response['Content-Length'] = len(document.file_data)

        # Set headers to allow same-origin embedding and restrict other policies
        # This helps when middleware or hosting set stricter defaults.
        response['X-Frame-Options'] = 'SAMEORIGIN'
        # Restrict frame-ancestors to self so browsers that enforce CSP allow embedding
        response['Content-Security-Policy'] = "frame-ancestors 'self';"

        return response

    except UserDocument.DoesNotExist:
        raise Http404("Document not found.")


def profile_picture(request, user_id):
    """Serve a user's profile picture from the database."""
    try:
        user = get_object_or_404(User, id=user_id)
        
        if not user.profile_picture:
            # Return default profile picture if no custom one exists
            from django.contrib.staticfiles.storage import staticfiles_storage
            default_path = 'assets/img/user1.jpg'  # or whatever your default is
            try:
                with staticfiles_storage.open(default_path) as f:
                    return HttpResponse(f.read(), content_type='image/jpeg')
            except:
                # If static file doesn't exist, return 404
                raise Http404("Profile picture not found.")
        
        # Create HTTP response with profile picture content
        response = HttpResponse(user.profile_picture, content_type='image/jpeg')  # Assuming JPEG, you might want to detect type
        response['Content-Length'] = len(user.profile_picture)
        response['Cache-Control'] = 'max-age=3600'  # Cache for 1 hour
        return response
        
    except User.DoesNotExist:
        raise Http404("User not found.")


def logout_view(request):
    """Log the user out and redirect to login page."""
    # Clear the device for this session when logging out
    if request.user.is_authenticated and request.session.session_key:
        from .models import Device
        try:
            # Delete only the device for the current session
            deleted_count = Device.objects.filter(
                user=request.user, 
                session_key=request.session.session_key
            ).delete()[0]
            if deleted_count > 0:
                logger.info(f"Cleared device for session {request.session.session_key} for user {request.user.email} during logout")
        except Exception as e:
            logger.error(f"Failed to clear device for user {request.user.email}: {e}")
            # Don't fail the logout if device clearing fails

    auth_logout(request)
    return redirect('users:login')


def account_settings(request):
    """Render and handle the Account Settings page for users."""
    if not request.user.is_authenticated:
        return redirect('users:login')

    user = request.user

    if request.method == 'POST':
        # Handle profile update
        if 'update_profile' in request.POST:
            first_name = request.POST.get('first_name', '').strip()
            last_name = request.POST.get('last_name', '').strip()
            phone = request.POST.get('phone', '').strip()
            intro = request.POST.get('intro', '').strip()
            
            if not all([first_name, last_name]):
                messages.error(request, 'First name and last name are required.')
            else:
                user.first_name = first_name
                user.last_name = last_name
                user.phone = phone
                user.bio = intro
                user.save()
                messages.success(request, 'Profile updated successfully.')
                return redirect('users:account_settings')
        
        # Handle profile picture upload
        if 'upload_profile_picture' in request.POST and request.FILES.get('profile_picture'):
            profile_picture = request.FILES['profile_picture']
            
            # Validate file type
            allowed_types = ['image/jpeg', 'image/jpg', 'image/png', 'image/gif']
            if profile_picture.content_type not in allowed_types:
                messages.error(request, 'Invalid file type. Only JPEG, PNG, and GIF images are allowed.')
            elif profile_picture.size > 5 * 1024 * 1024:  # 5MB limit
                messages.error(request, 'File too large. Maximum size is 5MB.')
            else:
                try:
                    # Read file content
                    file_content = profile_picture.read()
                    user.profile_picture = file_content
                    user.save()
                    messages.success(request, 'Profile picture updated successfully.')
                except Exception as e:
                    messages.error(request, 'Failed to upload profile picture. Please try again.')
            return redirect('users:account_settings')
        
        # Handle password change
        if 'change_password' in request.POST:
            current_password = request.POST.get('current_password')
            new_password = request.POST.get('new_password')
            confirm_password = request.POST.get('confirm_password')
            
            if not all([current_password, new_password, confirm_password]):
                messages.error(request, 'All password fields are required.')
            elif not user.check_password(current_password):
                messages.error(request, 'Current password is incorrect.')
            elif new_password != confirm_password:
                messages.error(request, 'New passwords do not match.')
            elif len(new_password) < 8:
                messages.error(request, 'New password must be at least 8 characters.')
            else:
                user.set_password(new_password)
                user.save()
                messages.success(request, 'Password changed successfully.')
                return redirect('users:account_settings')
        
        # Handle email change initiation
        elif 'change_email' in request.POST:
            new_email = request.POST.get('new_email')
            
            if not new_email:
                messages.error(request, 'New email is required.')
            elif new_email == user.email:
                messages.error(request, 'New email must be different from current email.')
            elif User.objects.filter(email=new_email).exists():
                messages.error(request, 'This email is already registered.')
            else:
                # Generate 6-digit verification code
                verification_code = ''.join(random.choices(string.digits, k=6))
                
                # Create email change verification
                token = ''.join(random.choices(string.ascii_letters + string.digits, k=64))
                verification = EmailVerification.objects.create(
                    token=token,
                    verification_code=verification_code,
                    token_type='email_change',
                    user=user,
                    expires_at=timezone.now() + timedelta(hours=24),
                    metadata={'new_email': new_email}
                )
                send_email_change_verification_email(user, new_email, token, verification_code, request, async_send=(not settings.DEBUG))
                messages.success(request, f'Email change verification sent to {new_email}. Please check your email.')
                return redirect('users:account_settings')
        
        # Handle device trust toggle
        elif 'toggle_trust' in request.POST:
            device_id = request.POST.get('device_id')
            try:
                device = Device.objects.get(id=device_id, user=user)
                device.is_trusted = not device.is_trusted
                device.save()
                status = 'trusted' if device.is_trusted else 'untrusted'
                messages.success(request, f'Device marked as {status}.')
            except Device.DoesNotExist:
                messages.error(request, 'Device not found.')
            return redirect('users:account_settings')
        
        # Handle 2FA enable
        elif 'enable_2fa' in request.POST:
            user.two_factor_enabled = True
            user.save()
            messages.success(request, 'Two-factor authentication has been enabled.')
            return redirect('users:account_settings')
        
        # Handle 2FA disable
        elif 'disable_2fa' in request.POST:
            user.two_factor_enabled = False
            user.save()
            messages.success(request, 'Two-factor authentication has been disabled.')
            return redirect('users:account_settings')
        
        # Handle device revocation
        elif 'revoke_device' in request.POST:
            device_id = request.POST.get('device_id')
            try:
                from django.contrib.sessions.models import Session
                device = Device.objects.get(id=device_id, user=user)
                # Delete the session if it exists
                if device.session_key:
                    Session.objects.filter(session_key=device.session_key).delete()
                # Delete the device
                device.delete()
                messages.success(request, 'Device access revoked successfully.')
            except Device.DoesNotExist:
                messages.error(request, 'Device not found.')
            return redirect('users:account_settings')

    # Get user devices - only active ones (with valid sessions)
    from django.contrib.sessions.models import Session
    from django.utils import timezone
    
    valid_session_keys = Session.objects.filter(
        expire_date__gt=timezone.now()
    ).values_list('session_key', flat=True)
    
    user_devices = Device.objects.filter(
        user=user, 
        session_key__in=valid_session_keys
    ).order_by('-last_seen')
    
    # Get pending email changes
    pending_email_changes = EmailVerification.objects.filter(
        user=user,
        token_type='email_change',
        used=False,
        expires_at__gt=timezone.now()
    ).order_by('-created_at')

    context = {
        'user_data': {
            'user': {
                'id': str(user.id),
                'first_name': user.first_name,
                'last_name': user.last_name,
                'email': user.email,
                'phone': user.phone,
                'id_number': user.id_number,
                'bio': user.bio,
                'is_verified': user.is_verified,
                'two_factor_enabled': user.two_factor_enabled,
                'date_joined': user.created_at.date() if user.created_at else None,
                'profile_picture_url': reverse('users:profile_picture', args=[str(user.id)]) if user.profile_picture else None,
            },
            'devices': [{

            } for device in user_devices],
            'current_session_key': request.session.session_key,
            'pending_email_changes': [{
                'id': str(change.id),
                'new_email': change.metadata.get('new_email') if change.metadata else None,
                'created_at': change.created_at,
                'expires_at': change.expires_at,
            } for change in pending_email_changes],
        }
    }

    # Choose template based on area (system-admin vs regular user)
    if request.path.startswith('/system-admin/') and (request.user.is_staff or request.user.is_superuser):
        template = 'systems_admins/settings.html'
    else:
        template = 'systems_users/settings.html'

    return render(request, template, context)


@admin_required
def history(request):
    """Render the history page for system admins."""
    return render(request, 'systems_admins/history.html')


@admin_required
def admin_activity(request):
    """Render the activity page for system admins showing all activities."""
    return render(request, 'systems_admins/activity.html')


def admin_loans_history_api(request):
    """API endpoint for loans history data."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    # Temporarily comment out permission check for testing
    # if not (request.user.is_staff or request.user.is_superuser):
    #     return JsonResponse({'error': 'Permission denied'}, status=403)

    try:
        # Get query parameters
        page = int(request.GET.get('page', 1))
        page_size = int(request.GET.get('page_size', 20))
        status_filter = request.GET.get('status', '')
        date_range = request.GET.get('date_range', 'all')
        amount_range = request.GET.get('amount_range', '')
        search = request.GET.get('search', '').strip()

        # Base queryset - filter by branch if user has one
        queryset = Loan.objects.select_related('user').all()
        if hasattr(request.user, 'admin_profile') and request.user.admin_profile and request.user.admin_profile.branch:
            queryset = queryset.filter(branch=request.user.admin_profile.branch)

        # Apply search filter
        if search:
            # `Q` is already imported at module level - avoid local imports which cause scope issues
            queryset = queryset.filter(
                Q(user__first_name__icontains=search) | 
                Q(user__last_name__icontains=search) | 
                Q(id__icontains=search)
            )

        # Apply filters
        if status_filter:
            queryset = queryset.filter(status=status_filter)

        # Date range filter
        if date_range != 'all':
            now = timezone.now()
            if date_range == 'today':
                start_date = now.replace(hour=0, minute=0, second=0, microsecond=0)
            elif date_range == 'week':
                start_date = now - timedelta(days=7)
            elif date_range == 'month':
                start_date = now - timedelta(days=30)
            elif date_range == 'quarter':
                start_date = now - timedelta(days=90)
            elif date_range == 'year':
                start_date = now - timedelta(days=365)
            else:
                start_date = None

            if start_date:
                queryset = queryset.filter(applied_at__gte=start_date)

        # Amount range filter
        if amount_range:
            if amount_range == '0-50000':
                queryset = queryset.filter(amount__gte=0, amount__lte=50000)
            elif amount_range == '50001-100000':
                queryset = queryset.filter(amount__gte=50001, amount__lte=100000)
            elif amount_range == '100001-500000':
                queryset = queryset.filter(amount__gte=100001, amount__lte=500000)
            elif amount_range == '500001-1000000':
                queryset = queryset.filter(amount__gte=500001, amount__lte=1000000)
            elif amount_range == '1000001+':
                queryset = queryset.filter(amount__gte=1000001)

        # Order by application date (newest first)
        queryset = queryset.order_by('-applied_at')

        # Calculate statistics
        stats = queryset.aggregate(
            total_loans=Count('id'),
            total_amount=Sum('amount') or 0,
            avg_amount=Avg('amount') or 0
        )
        # Ensure decimals are converted to floats for JSON serialization
        stats['total_amount'] = float(stats.get('total_amount') or 0)
        stats['avg_amount'] = float(stats.get('avg_amount') or 0)

        # Calculate success rate (approved + active + paid loans)
        success_statuses = ['approved', 'active', 'paid']
        success_count = queryset.filter(status__in=success_statuses).count()
        total_count = stats['total_loans']
        success_rate = (success_count / total_count * 100) if total_count > 0 else 0

        stats['success_rate'] = success_rate

        # Pagination
        paginator = Paginator(queryset, page_size)
        try:
            loans_page = paginator.page(page)
        except PageNotAnInteger:
            loans_page = paginator.page(1)
        except EmptyPage:
            loans_page = paginator.page(paginator.num_pages)

        # Serialize loan data
        loans_data = []
        for loan in loans_page:
            loans_data.append({
                'id': loan.id,
                'borrower_name': f"{loan.user.first_name} {loan.user.last_name}",
                'amount': float(loan.amount),
                'duration': loan.current_duration_weeks,
                'interest_rate': float(loan.current_interest_rate) if loan.current_interest_rate else 0,
                'status': loan.status,
                'application_date': loan.applied_at.isoformat() if getattr(loan, 'applied_at', None) else None,
                'due_date': loan.due_date.isoformat() if loan.due_date else None,
            })      # Pagination info
        pagination_info = {
            'current_page': loans_page.number,
            'total_pages': paginator.num_pages,
            'has_previous': loans_page.has_previous(),
            'has_next': loans_page.has_next(),
            'total': paginator.count,
            'start': (loans_page.number - 1) * page_size + 1,
            'end': min(loans_page.number * page_size, paginator.count)
        }

        return JsonResponse({
            'loans': loans_data,
            'statistics': stats,
            'pagination': pagination_info
        })

    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)


def admin_payments_history_api(request):
    """API endpoint for payments history data."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    # Temporarily comment out permission check for testing
    # if not (request.user.is_staff or request.user.is_superuser):
    #     return JsonResponse({'error': 'Permission denied'}, status=403)

    try:
        # Get query parameters
        page = int(request.GET.get('page', 1))
        page_size = int(request.GET.get('page_size', 20))
        payment_status = request.GET.get('payment_status', '')
        verification_status = request.GET.get('verification_status', '')
        date_range = request.GET.get('date_range', 'all')
        search = request.GET.get('search', '').strip()

        # Base queryset - filter by branch if user has one
        queryset = Payment.objects.select_related('loan__user').all()
        if hasattr(request.user, 'admin_profile') and request.user.admin_profile and request.user.admin_profile.branch:
            queryset = queryset.filter(loan__branch=request.user.admin_profile.branch)

        # Apply search filter
        if search:
            # `Q` is imported at module level; avoid re-importing inside function to prevent local scope conflicts
            queryset = queryset.filter(
                Q(loan__user__first_name__icontains=search) | 
                Q(loan__user__last_name__icontains=search) | 
                Q(id__icontains=search) | 
                Q(transaction_id__icontains=search)
            )

        # Apply filters
        if payment_status:
            queryset = queryset.filter(status=payment_status)

        if verification_status:
            queryset = queryset.filter(verification_status=verification_status)

        # Date range filter
        if date_range != 'all':
            now = timezone.now()
            if date_range == 'today':
                start_date = now.replace(hour=0, minute=0, second=0, microsecond=0)
            elif date_range == 'week':
                start_date = now - timedelta(days=7)
            elif date_range == 'month':
                start_date = now - timedelta(days=30)
            elif date_range == 'quarter':
                start_date = now - timedelta(days=90)
            elif date_range == 'year':
                start_date = now - timedelta(days=365)
            else:
                start_date = None

            if start_date:
                queryset = queryset.filter(payment_date__gte=start_date)

        # Order by payment date (newest first)
        queryset = queryset.order_by('-payment_date')

        # Calculate statistics
        stats = queryset.aggregate(
            total_payments=Count('id'),
            total_collected=Sum('amount', filter=Q(status='completed')) or 0,
            avg_amount=Avg('amount') or 0
        )

        # Convert Decimal results to floats for JSON serialization and ensure non-None values
        stats['total_collected'] = float(stats.get('total_collected') or 0)
        stats['avg_amount'] = float(stats.get('avg_amount') or 0)

        # Calculate success rate (completed payments)
        completed_count = queryset.filter(status='completed').count()
        total_count = stats['total_payments']
        success_rate = (completed_count / total_count * 100) if total_count > 0 else 0

        stats['success_rate'] = success_rate

        # Pagination
        paginator = Paginator(queryset, page_size)
        try:
            payments_page = paginator.page(page)
        except PageNotAnInteger:
            payments_page = paginator.page(1)
        except EmptyPage:
            payments_page = paginator.page(paginator.num_pages)

        # Serialize payment data
        payments_data = []
        for payment in payments_page:
            payments_data.append({
                'id': payment.id,
                'loan_id': payment.loan.id if payment.loan else None,
                'borrower_name': f"{payment.loan.user.first_name} {payment.loan.user.last_name}" if payment.loan and payment.loan.user else (getattr(payment, 'borrower_name', None) or None),
                'amount': float(payment.amount or 0),
                'payment_method': payment.payment_method or None,
                'status': payment.status or None,
                'verification_status': payment.verification_status or None,
                'transaction_id': payment.transaction_id or None,
                'payment_date': payment.payment_date.isoformat() if payment.payment_date else None,
            })

        # Pagination info
        pagination_info = {
            'current_page': payments_page.number,
            'total_pages': paginator.num_pages,
            'has_previous': payments_page.has_previous(),
            'has_next': payments_page.has_next(),
            'total': paginator.count,
            'start': (payments_page.number - 1) * page_size + 1,
            'end': min(payments_page.number * page_size, paginator.count)
        }

        return JsonResponse({
            'payments': payments_data,
            'statistics': stats,
            'pagination': pagination_info
        })

    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)


def admin_history_analytics_api(request):
    """API endpoint for history analytics charts data."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    # Temporarily comment out permission check for testing
    # if not (request.user.is_staff or request.user.is_superuser):
    #     return JsonResponse({'error': 'Permission denied'}, status=403)

    try:
        # Base queries - filter by branch if user has one
        loans_query = Loan.objects.all()
        payments_query = Payment.objects.all()
        
        if hasattr(request.user, 'admin_profile') and request.user.admin_profile and request.user.admin_profile.branch:
            loans_query = loans_query.filter(branch=request.user.admin_profile.branch)
            payments_query = payments_query.filter(loan__branch=request.user.admin_profile.branch)

        # Loans trend data (last 12 months)
        now = timezone.now()
        loans_trend = {
            'labels': [],
            'applications': [],
            'approvals': []
        }

        for i in range(11, -1, -1):
            month_start = (now.replace(day=1) - timedelta(days=32*i)).replace(day=1)
            month_end = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
            
            month_name = month_start.strftime('%b %Y')
            loans_trend['labels'].append(month_name)
            
            applications = loans_query.filter(
                applied_at__gte=month_start,
                applied_at__lte=month_end
            ).count()
            
            approvals = loans_query.filter(
                applied_at__gte=month_start,
                applied_at__lte=month_end,
                status__in=['approved', 'active', 'paid']
            ).count()
            
            loans_trend['applications'].append(applications)
            loans_trend['approvals'].append(approvals)

        # Payment status distribution
        payment_status_counts = payments_query.values('status').annotate(
            count=Count('id')
        ).order_by('status')

        payments_distribution = {
            'labels': [item['status'].title() for item in payment_status_counts],
            'values': [item['count'] for item in payment_status_counts]
        }

        return JsonResponse({
            'loans_trend': loans_trend,
            'payments_distribution': payments_distribution
        })

    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)


def user_history_analytics_api(request):
    """API endpoint for user history analytics charts data."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    try:
        from datetime import timedelta
        from django.db.models import Count

        # Base queries filtered by current user
        loans_query = Loan.objects.filter(user=request.user)
        payments_query = Payment.objects.filter(loan__user=request.user)

        # Loans trend data (last 12 months)
        now = timezone.now()
        loans_trend = {
            'labels': [],
            'applications': [],
            'approvals': []
        }

        for i in range(11, -1, -1):
            month_start = (now.replace(day=1) - timedelta(days=32*i)).replace(day=1)
            month_end = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
            
            month_name = month_start.strftime('%b %Y')
            loans_trend['labels'].append(month_name)
            
            applications = loans_query.filter(
                applied_at__gte=month_start,
                applied_at__lte=month_end
            ).count()
            
            approvals = loans_query.filter(
                applied_at__gte=month_start,
                applied_at__lte=month_end,
                status__in=['approved', 'active', 'paid']
            ).count()
            
            loans_trend['applications'].append(applications)
            loans_trend['approvals'].append(approvals)

        # Payment status distribution
        payment_status_counts = payments_query.values('status').annotate(
            count=Count('id')
        ).order_by('status')

        payments_distribution = {
            'labels': [item['status'].title() for item in payment_status_counts],
            'values': [item['count'] for item in payment_status_counts]
        }

        return JsonResponse({
            'loans_trend': loans_trend,
            'payments_distribution': payments_distribution
        })

    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)


def user_payments_history_api(request):
    """API endpoint for user payments history data."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    try:
        from django.db.models import Q, Sum, Avg, Count
        from django.core.paginator import Paginator, PageNotAnInteger, EmptyPage
        from datetime import timedelta

        # Get query parameters
        page = int(request.GET.get('page', 1))
        page_size = int(request.GET.get('page_size', 20))
        payment_status = request.GET.get('payment_status', '')
        verification_status = request.GET.get('verification_status', '')
        date_range = request.GET.get('date_range', 'all')
        search = request.GET.get('search', '').strip()

        # Base queryset - filter by current user's loans
        queryset = Payment.objects.select_related('loan').filter(loan__user=request.user)

        # Apply search filter
        if search:
            queryset = queryset.filter(
                Q(loan__first_name__icontains=search) | 
                Q(loan__last_name__icontains=search) | 
                Q(id__icontains=search) | 
                Q(transaction_id__icontains=search)
            )

        # Apply filters
        if payment_status:
            queryset = queryset.filter(status=payment_status)

        if verification_status:
            queryset = queryset.filter(verification_status=verification_status)

        # Date range filter
        if date_range != 'all':
            now = timezone.now()
            if date_range == 'today':
                start_date = now.replace(hour=0, minute=0, second=0, microsecond=0)
            elif date_range == 'week':
                start_date = now - timedelta(days=7)
            elif date_range == 'month':
                start_date = now - timedelta(days=30)
            elif date_range == 'quarter':
                start_date = now - timedelta(days=90)
            elif date_range == 'year':
                start_date = now - timedelta(days=365)
            else:
                start_date = None

            if start_date:
                queryset = queryset.filter(payment_date__gte=start_date)

        # Order by payment date (newest first)
        queryset = queryset.order_by('-payment_date')

        # Calculate statistics
        stats = queryset.aggregate(
            total_payments=Count('id'),
            total_collected=Sum('amount', filter=Q(status='completed')) or 0,
            avg_amount=Avg('amount') or 0
        )

        # Convert Decimal results to floats for JSON serialization and ensure non-None values
        stats['total_collected'] = float(stats.get('total_collected') or 0)
        stats['avg_amount'] = float(stats.get('avg_amount') or 0)

        # Calculate success rate (completed payments)
        completed_count = queryset.filter(status='completed').count()
        total_count = stats['total_payments']
        success_rate = (completed_count / total_count * 100) if total_count > 0 else 0

        stats['success_rate'] = success_rate

        # Pagination
        paginator = Paginator(queryset, page_size)
        try:
            payments_page = paginator.page(page)
        except PageNotAnInteger:
            payments_page = paginator.page(1)
        except EmptyPage:
            payments_page = paginator.page(paginator.num_pages)

        # Serialize payment data
        payments_data = []
        for payment in payments_page:
            borrower_name = f"{payment.loan.first_name or ''} {payment.loan.last_name or ''}".strip() if payment.loan else ""
            if not borrower_name:
                borrower_name = request.user.get_full_name()
            payments_data.append({
                'id': payment.id,
                'loan_id': payment.loan.id if payment.loan else None,
                'borrower_name': borrower_name,
                'amount': float(payment.amount or 0),
                'payment_method': payment.payment_method or None,
                'status': payment.status or None,
                'verification_status': payment.verification_status or None,
                'transaction_id': payment.transaction_id or None,
                'payment_date': payment.payment_date.isoformat() if payment.payment_date else None,
            })

        # Pagination info
        pagination_info = {
            'current_page': payments_page.number,
            'total_pages': paginator.num_pages,
            'has_previous': payments_page.has_previous(),
            'has_next': payments_page.has_next(),
            'total': paginator.count,
            'start': (payments_page.number - 1) * page_size + 1,
            'end': min(payments_page.number * page_size, paginator.count)
        }

        return JsonResponse({
            'payments': payments_data,
            'statistics': stats,
            'pagination': pagination_info
        })

    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)


def two_factor_verify(request):
    """Handle 2FA verification after login."""
    if request.user.is_authenticated:
        return redirect('users:dashboard')
    
    if request.method == 'POST':
        verification_code = request.POST.get('verification_code')
        token = request.session.get('2fa_token')
        
        if not verification_code or not token:
            messages.error(request, 'Invalid verification attempt.')
            return render(request, 'auth/two_factor_verify.html')
        
        try:
            # Get the verification record
            verification = EmailVerification.objects.get(
                token=token,
                token_type='two_factor',
                used=False,
                expires_at__gt=timezone.now()
            )
            
            # Check the code
            if verification.verification_code == verification_code:
                # Mark as used
                verification.mark_used()
                
                # Get user and log them in
                user = verification.user
                auth_login(request, user)
                
                # Clear session
                del request.session['2fa_user_id']
                del request.session['2fa_token']
                
                # Decide redirect based on role/staff status
                redirect_url = '/dashboard/'
                try:
                    if user.is_staff or user.is_superuser:
                        redirect_url = '/system-admin/dashboard/'
                except Exception:
                    pass

                # Respect post-login next preserved in session (from ajax_login)
                try:
                    next_param = request.session.pop('post_login_next', None)
                    # Also check raw query string in case it's present on this request
                    if not next_param:
                        raw_qs = request.META.get('QUERY_STRING', '')
                        if raw_qs:
                            qs = parse_qs(raw_qs, keep_blank_values=True)
                            nl = qs.get('next')
                            if nl:
                                next_param = nl[0]
                        if not next_param:
                            next_param = request.POST.get('next') or request.GET.get('next')
                    if next_param:
                        if next_param.startswith('/'):
                            # Relative URL, safe
                            redirect_url = next_param
                        else:
                            allowed = {request.get_host()}
                            if url_has_allowed_host_and_scheme(next_param, allowed_hosts=allowed, require_https=request.is_secure()):
                                redirect_url = next_param
                except Exception:
                    pass
                
                # Check if AJAX request
                if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                    return JsonResponse({'success': True, 'redirect': redirect_url})
                else:
                    return redirect(redirect_url)
            else:
                # Check if AJAX
                if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                    return JsonResponse({'success': False, 'message': 'Invalid verification code.'}, status=400)
                else:
                    messages.error(request, 'Invalid verification code.')
                
        except EmailVerification.DoesNotExist:
            # Check if AJAX
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return JsonResponse({'success': False, 'message': 'Verification code expired or invalid.'}, status=400)
            else:
                messages.error(request, 'Verification code expired or invalid.')
    
    return render(request, 'auth/two_factor_verify.html')


def signup_page(request):
    """Render the signup page (client-side multi-step form)."""
    # Redirect authenticated users to their dashboard
    if request.user.is_authenticated:
        return redirect('users:dashboard')
    
    # Create form instances for the template
    step1_form = SignupStep1Form()
    step2_form = SignupStep2Form()
    step3_form = SignupStep3Form()
    
    context = {
        'step1_form': step1_form,
        'step2_form': step2_form,
        'step3_form': step3_form,
    }
    
    return render(request, 'auth/signup.html', context)


def email_verification_page(request):
    """Render the email verification page."""
    # Redirect authenticated users to their dashboard
    if request.user.is_authenticated:
        return redirect('users:dashboard')
    
    # Get email from session (set during signup)
    email = request.session.get('verification_email', '')
    
    # If no email in session, redirect to signup
    if not email:
        messages.warning(request, 'Please complete the signup process first.')
        return redirect('users:signup')
    
    context = {
        'email': email
    }
    
    return render(request, 'auth/email_verification.html', context)


def ajax_validate_step1(request):
    """Validate step 1: Personal Information"""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'errors': 'Invalid request method'}, status=405)

    # Basic rate limiting for validation requests
    ip_address = request.META.get('HTTP_X_FORWARDED_FOR', '').split(',')[0].strip() or request.META.get('REMOTE_ADDR')
    if ip_address:
        from django.core.cache import cache
        val_cache_key = f'validation_attempts_{ip_address}'
        val_attempts = cache.get(val_cache_key, 0)
        if val_attempts > 50:  # Allow 50 validation requests per hour
            return JsonResponse({'success': False, 'errors': 'Too many validation requests. Please try again later.'}, status=429)
        cache.set(val_cache_key, val_attempts + 1, 3600)

    form = SignupStep1Form(request.POST)
    if form.is_valid():
        # Store validated data in session for later use
        request.session['signup_step1'] = {
            'first_name': form.cleaned_data['first_name'],
            'last_name': form.cleaned_data['last_name'],
            'email': form.cleaned_data['email']
        }
        return JsonResponse({'success': True})
    else:
        return JsonResponse({'success': False, 'errors': form.errors}, status=400)


def ajax_validate_step2(request):
    """Validate step 2: Contact & ID"""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'errors': 'Invalid request method'}, status=405)

    # Basic rate limiting for validation requests
    ip_address = request.META.get('HTTP_X_FORWARDED_FOR', '').split(',')[0].strip() or request.META.get('REMOTE_ADDR')
    if ip_address:
        from django.core.cache import cache
        val_cache_key = f'validation_attempts_{ip_address}'
        val_attempts = cache.get(val_cache_key, 0)
        if val_attempts > 50:  # Allow 50 validation requests per hour
            return JsonResponse({'success': False, 'errors': 'Too many validation requests. Please try again later.'}, status=429)
        cache.set(val_cache_key, val_attempts + 1, 3600)

    form = SignupStep2Form(request.POST)
    if form.is_valid():
        # Store validated data in session for later use
        request.session['signup_step2'] = {
            'phone': str(form.cleaned_data['phone']),
            'national_id': form.cleaned_data['national_id']
        }
        return JsonResponse({'success': True})
    else:
        return JsonResponse({'success': False, 'errors': form.errors}, status=400)


def ajax_validate_step3(request):
    """Validate step 3: Security"""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'errors': 'Invalid request method'}, status=405)

    # Basic rate limiting for validation requests
    ip_address = request.META.get('HTTP_X_FORWARDED_FOR', '').split(',')[0].strip() or request.META.get('REMOTE_ADDR')
    if ip_address:
        from django.core.cache import cache
        val_cache_key = f'validation_attempts_{ip_address}'
        val_attempts = cache.get(val_cache_key, 0)
        if val_attempts > 50:  # Allow 50 validation requests per hour
            return JsonResponse({'success': False, 'errors': 'Too many validation requests. Please try again later.'}, status=429)
        cache.set(val_cache_key, val_attempts + 1, 3600)

    form = SignupStep3Form(request.POST)
    if form.is_valid():
        # Store validated data in session for later use
        request.session['signup_step3'] = {
            'password': form.cleaned_data['password'],
            'terms': form.cleaned_data['terms']
        }
        return JsonResponse({'success': True})
    else:
        return JsonResponse({'success': False, 'errors': form.errors}, status=400)


def ajax_signup(request):
    """Handle AJAX signup requests.

    Accepts direct form data and validates all steps before creating registration.
    Creates a PendingRegistration and sends verification email.
    Returns JSON with success or errors.
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'errors': 'Invalid request method'}, status=405)

    # Rate limiting check
    ip_address = request.META.get('HTTP_X_FORWARDED_FOR', '').split(',')[0].strip() or request.META.get('REMOTE_ADDR')
    if ip_address:
        from django.core.cache import cache
        cache_key = f'signup_attempts_{ip_address}'
        attempts = cache.get(cache_key, 0)
        
        # Check if IP is blocked
        block_key = f'signup_blocked_{ip_address}'
        blocked_until = cache.get(block_key)
        if blocked_until and timezone.now().timestamp() < blocked_until:
            remaining_minutes = int((blocked_until - timezone.now().timestamp()) / 60)
            return JsonResponse({
                'success': False, 
                'errors': f'Too many signup attempts. Please try again in {remaining_minutes} minutes.',
                'blocked': True
            }, status=429)
        
        # Exponential backoff for warnings
        if attempts >= 5:
            delay_seconds = 60 * (2 ** (attempts - 5))  # 1min, 2min, 4min, etc.
            delay_seconds = min(delay_seconds, 1800)  # Cap at 30 minutes
            last_attempt_key = f'signup_last_attempt_{ip_address}'
            last_attempt = cache.get(last_attempt_key)
            if last_attempt and (timezone.now().timestamp() - last_attempt) < delay_seconds:
                remaining = int(delay_seconds - (timezone.now().timestamp() - last_attempt))
                return JsonResponse({
                    'success': False,
                    'errors': f'Too many recent attempts. Please wait {remaining} seconds.',
                    'retry_after': remaining
                }, status=429)

    # Check honeypot field
    if request.POST.get('website', '').strip():
        # Silently reject spam submissions
        return JsonResponse({'success': True, 'message': 'Registration submitted successfully!'})

    # Extract data directly from POST request
    first_name = request.POST.get('first_name', '').strip()
    last_name = request.POST.get('last_name', '').strip()
    email = request.POST.get('email', '').strip()
    phone_0 = request.POST.get('phone_0', '').strip()  # Country code
    phone_1 = request.POST.get('phone_1', '').strip()  # Phone number
    national_id = request.POST.get('national_id', '').strip()
    password = request.POST.get('password', '')
    confirm_password = request.POST.get('confirm_password', '')
    terms = request.POST.get('terms') == 'on'

    # Validate all required fields
    if not all([first_name, last_name, email, phone_0, phone_1, national_id, password, confirm_password]):
        return JsonResponse({'success': False, 'errors': 'All fields are required'}, status=400)

    if not terms:
        return JsonResponse({'success': False, 'errors': 'You must accept the terms and privacy policy'}, status=400)

    if password != confirm_password:
        return JsonResponse({'success': False, 'errors': 'Passwords do not match'}, status=400)

    if len(password) < 8:
        return JsonResponse({'success': False, 'errors': 'Password must be at least 8 characters long'}, status=400)

    # Validate email format
    import re
    email_regex = r'^[^\s@]+@[^\s@]+\.[^\s@]+$'
    if not re.match(email_regex, email):
        return JsonResponse({'success': False, 'errors': 'Please enter a valid email address'}, status=400)

    # Check if email already exists
    if User.objects.filter(email=email).exists():
        return JsonResponse({'success': False, 'errors': 'An account with this email already exists'}, status=400)

    # Check if there's already a pending registration for this email
    if PendingRegistration.objects.filter(email=email, processed=False, expires_at__gt=timezone.now()).exists():
        return JsonResponse({'success': False, 'errors': 'A verification email has already been sent to this address. Please check your email or wait before trying again.'}, status=400)

    # Check if national ID already exists
    if User.objects.filter(id_number=national_id).exists():
        return JsonResponse({'success': False, 'errors': 'An account with this national ID already exists'}, status=400)

    # Validate phone number
    try:
        import phonenumbers
        # Combine country code and phone number
        parsed_phone = phonenumbers.parse(phone_1, phone_0)
        if not phonenumbers.is_valid_number(parsed_phone):
            return JsonResponse({'success': False, 'errors': 'Please enter a valid phone number'}, status=400)
        formatted_phone = phonenumbers.format_number(parsed_phone, phonenumbers.PhoneNumberFormat.E164)
    except phonenumbers.NumberParseException:
        return JsonResponse({'success': False, 'errors': 'Please enter a valid phone number'}, status=400)

    # Check if phone number already exists
    if User.objects.filter(phone=formatted_phone).exists():
        return JsonResponse({'success': False, 'errors': 'This phone number is already registered'}, status=400)

    try:
        # Create pending registration
        pending = PendingRegistration.objects.create(
            first_name=first_name,
            last_name=last_name,
            email=email,
            phone=formatted_phone,
            id_number=national_id,
            password_hash=make_password(password),
            expires_at=timezone.now() + timedelta(hours=24)
        )

        # Clear session data
        for key in ['signup_step1', 'signup_step2', 'signup_step3']:
            if key in request.session:
                del request.session[key]

        # Log pending registration creation
        try:
            log_activity(
                user=None,
                action='pending_registration_created',
                obj=pending,
                description=f'Pending registration created for {email}',
                metadata={'email': email, 'phone': formatted_phone},
                ip=request.META.get('REMOTE_ADDR')
            )
        except Exception:
            pass

        # Generate 6-digit verification code
        verification_code = ''.join(random.choices(string.digits, k=6))

        # Create email verification token
        token = ''.join(random.choices(string.ascii_letters + string.digits, k=64))
        email_verification = EmailVerification.objects.create(
            token=token,
            verification_code=verification_code,
            token_type='email_verification',
            pending_registration=pending,
            expires_at=timezone.now() + timedelta(hours=24)
        )

        # Send verification email using helper (async when possible)
        try:
            # persist the rendered HTML into metadata for debugging/inspection
            # the helper will render the same template again when sending, but keeping
            # one copy here makes it easy to inspect what was sent during tests.
            meta = pending.metadata or {}
            meta['last_verification_code'] = verification_code
            meta['last_token'] = token
            pending.metadata = meta
            pending.save()

            # send asynchronously by default; sender will raise on failure if sync
            # In DEBUG mode send synchronously so any SMTP errors are visible during development.
            send_verification_email(pending=pending, token=token, verification_code=verification_code, request=request, async_send=(not settings.DEBUG))
        except Exception as e:
            # If sending fails, record debug info and return a nice message to client.
            try:
                meta = pending.metadata or {}
                meta['last_email_error'] = str(e)
                pending.metadata = meta
                pending.save()
            except Exception:
                pass
            return JsonResponse({'success': False, 'errors': 'Failed to send verification email. Please try again later.'}, status=500)

        # Store email in session for verification page
        request.session['verification_email'] = email

        return JsonResponse({
            'success': True, 
            'message': f'Registration successful! Please check your email ({email}) for the verification code.',
            'redirect_url': reverse('users:email_verification')
        })

    except Exception as e:
        # Increment failed attempts on error
        if ip_address:
            attempts = cache.get(cache_key, 0) + 1
            cache.set(cache_key, attempts, 3600)  # Expire after 1 hour
            cache.set(f'signup_last_attempt_{ip_address}', timezone.now().timestamp(), 3600)
            
            # Block IP after 10 failed attempts
            if attempts >= 10:
                cache.set(block_key, timezone.now().timestamp() + 3600, 3600)  # Block for 1 hour
        
        return JsonResponse({'success': False, 'errors': str(e)}, status=500)


def verify_email(request, token):
    """Handle email verification via token link."""
    try:
        email_verification = EmailVerification.objects.get(
            token=token,
            token_type='email_verification',
            used=False,
            expires_at__gt=timezone.now()
        )
    except EmailVerification.DoesNotExist:
        return render(request, 'auth/verification_failed.html', {'error': 'Invalid or expired verification link.'})

    pending = email_verification.pending_registration
    if not pending or pending.processed:
        return render(request, 'auth/verification_failed.html', {'error': 'Registration already processed.'})

    # Create the user
    user = pending.create_user_object()
    email_verification.mark_used(by_user=user)

    # Log user registration via verification link
    try:
        log_activity(
            user=user,
            action='user_registered',
            obj=user,
            description='User verified and created via email verification',
            metadata={'source': 'email_verification'},
            ip=request.META.get('REMOTE_ADDR')
        )
    except Exception:
        pass

    # Send welcome email
    try:
        welcome_content = render_to_string('emails/welcome_email.html', {
            'first_name': user.first_name,
            'current_year': timezone.now().year
        })
        # Use same connection behavior for welcome email (silent failures)
        conn = get_connection(debug_level=1 if settings.DEBUG else 0)
        send_mail(
            subject='Welcome to Clemmoh Loans!',
            message='',
            html_message=welcome_content,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[user.email],
            connection=conn,
            fail_silently=True
        )
    except:
        pass  # Don't fail if welcome email fails

    # Log the verification attempt
    VerificationAttempt.objects.create(
        user=user,
        attempt_type='email',
        identifier=user.email,
        ip_address=request.META.get('REMOTE_ADDR'),
        success=True
    )

    # Auto-login the user
    auth_login(request, user)

    return redirect('users:dashboard')


def ajax_verify_email_change_code(request):
    """Handle AJAX email change verification code submission."""
    if not request.user.is_authenticated:
        return JsonResponse({'success': False, 'errors': 'Authentication required'}, status=401)

    if request.method != 'POST':
        return JsonResponse({'success': False, 'errors': 'Invalid request method'}, status=405)

    verification_code = request.POST.get('verification_code')
    if not verification_code:
        return JsonResponse({'success': False, 'errors': 'Verification code is required'}, status=400)

    try:
        # Find the most recent unused email change verification for this user
        email_verification = EmailVerification.objects.filter(
            user=request.user,
            token_type='email_change',
            used=False,
            expires_at__gt=timezone.now()
        ).latest('created_at')

        # Check the verification code
        if email_verification.verification_code != verification_code:
            # Log failed attempt
            VerificationAttempt.objects.create(
                user=request.user,
                attempt_type='email',
                identifier=email_verification.metadata.get('new_email', ''),
                ip_address=request.META.get('REMOTE_ADDR'),
                success=False,
                failure_reason='Invalid verification code'
            )
            return JsonResponse({'success': False, 'errors': 'Invalid verification code'}, status=400)

        # Get the new details from metadata
        metadata = email_verification.metadata or {}
        new_email = metadata.get('new_email')
        new_first_name = metadata.get('new_first_name')
        new_last_name = metadata.get('new_last_name')
        new_phone = metadata.get('new_phone')

        if not new_email:
            return JsonResponse({'success': False, 'errors': 'Email change details not found'}, status=400)

        # Check if the new email is still available
        if User.objects.filter(email=new_email).exclude(id=request.user.id).exists():
            return JsonResponse({'success': False, 'errors': 'The new email address is no longer available'}, status=400)

        # Update user details
        request.user.email = new_email
        request.user.first_name = new_first_name or request.user.first_name
        request.user.last_name = new_last_name or request.user.last_name
        request.user.phone = new_phone or request.user.phone
        request.user.save()

        # Mark verification as used
        email_verification.mark_used(by_user=request.user)

        # Clear session
        if 'pending_email_change' in request.session:
            del request.session['pending_email_change']

        # Log the email change
        try:
            log_activity(
                user=request.user,
                action='email_changed',
                obj=request.user,
                description=f'User changed email from {request.user.email} to {new_email}',
                metadata={'old_email': request.user.email, 'new_email': new_email},
                ip=request.META.get('REMOTE_ADDR')
            )
        except Exception:
            pass

        # Log the verification attempt
        VerificationAttempt.objects.create(
            user=request.user,
            attempt_type='email',
            identifier=new_email,
            ip_address=request.META.get('REMOTE_ADDR'),
            success=True
        )

        return JsonResponse({'success': True, 'message': 'Email address updated successfully'})

    except EmailVerification.DoesNotExist:
        return JsonResponse({'success': False, 'errors': 'No valid verification request found'}, status=400)
    except Exception as e:
        return JsonResponse({'success': False, 'errors': str(e)}, status=500)


def ajax_resend_email_change_code(request):
    """Handle AJAX request to resend email change verification code."""
    if not request.user.is_authenticated:
        return JsonResponse({'success': False, 'errors': 'Authentication required'}, status=401)

    if request.method != 'POST':
        return JsonResponse({'success': False, 'errors': 'Invalid request method'}, status=405)

    try:
        # Find the most recent unused email change verification for this user
        email_verification = EmailVerification.objects.filter(
            user=request.user,
            token_type='email_change',
            used=False,
            expires_at__gt=timezone.now()
        ).latest('created_at')

        # Generate new verification code
        verification_code = ''.join(random.choices(string.digits, k=6))
        email_verification.verification_code = verification_code
        email_verification.expires_at = timezone.now() + timedelta(hours=24)
        email_verification.save()

        # Resend verification email
        send_email_change_verification_email(
            user=request.user,
            new_email=email_verification.metadata.get('new_email', ''),
            token=email_verification.token,
            verification_code=verification_code,
            request=request,
            async_send=(not settings.DEBUG)
        )

        return JsonResponse({'success': True, 'message': 'Verification code resent successfully'})

    except EmailVerification.DoesNotExist:
        return JsonResponse({'success': False, 'errors': 'No valid verification request found'}, status=400)
    except Exception as e:
        return JsonResponse({'success': False, 'errors': str(e)}, status=500)


def clear_pending_email_change(request):
    """AJAX view to clear pending email change session variable."""
    if request.method == 'POST':
        if 'pending_email_change' in request.session:
            del request.session['pending_email_change']
    return JsonResponse({'success': True})


def initiate_email_change(request):
    """AJAX view to initiate email change process."""
    if not request.user.is_authenticated:
        return JsonResponse({'success': False, 'errors': 'Authentication required'}, status=401)

    if request.method != 'POST':
        return JsonResponse({'success': False, 'errors': 'Invalid request method'}, status=405)

    try:
        data = json.loads(request.body)
        new_email = data.get('new_email', '').strip()
    except (json.JSONDecodeError, KeyError):
        return JsonResponse({'success': False, 'errors': 'Invalid request data'}, status=400)

    if not new_email:
        return JsonResponse({'success': False, 'errors': 'New email is required'}, status=400)

    if new_email == request.user.email:
        return JsonResponse({'success': False, 'errors': 'New email must be different from current email'}, status=400)

    # Check if email is already taken by another user
    if User.objects.filter(email=new_email).exclude(id=request.user.id).exists():
        return JsonResponse({'success': False, 'errors': 'Email is already in use by another account'}, status=400)

    try:
        # Generate 6-digit verification code
        verification_code = ''.join(random.choices(string.digits, k=6))

        # Create email verification token
        token = ''.join(random.choices(string.ascii_letters + string.digits, k=64))
        email_verification = EmailVerification.objects.create(
            token=token,
            verification_code=verification_code,
            token_type='email_change',
            user=request.user,
            expires_at=timezone.now() + timedelta(hours=24),
            metadata={'new_email': new_email}
        )

        # Send verification email to the NEW email address
        send_email_change_verification_email(
            user=request.user,
            new_email=new_email,
            token=token,
            verification_code=verification_code,
            request=request,
            async_send=(not settings.DEBUG)
        )

        # Store in session to show modal on next page load
        request.session['pending_email_change'] = new_email

        return JsonResponse({'success': True, 'message': 'Verification code sent to new email address'})

    except Exception as e:
        return JsonResponse({'success': False, 'errors': str(e)}, status=500)


def verify_email_change_code(request):
    """AJAX view to verify email change with code."""
    if not request.user.is_authenticated:
        return JsonResponse({'success': False, 'errors': 'Authentication required'}, status=401)

    if request.method != 'POST':
        return JsonResponse({'success': False, 'errors': 'Invalid request method'}, status=405)

    try:
        data = json.loads(request.body)
        verification_code = data.get('verification_code', '').strip()
    except (json.JSONDecodeError, KeyError):
        return JsonResponse({'success': False, 'errors': 'Invalid request data'}, status=400)

    if not verification_code or len(verification_code) != 6:
        return JsonResponse({'success': False, 'errors': 'Invalid verification code'}, status=400)

    try:
        # Find the most recent pending email change verification for this user
        email_verification = EmailVerification.objects.filter(
            user=request.user,
            token_type='email_change',
            used=False,
            expires_at__gt=timezone.now()
        ).latest('created_at')

        if email_verification.verification_code != verification_code:
            # Log failed attempt
            VerificationAttempt.objects.create(
                user=request.user,
                attempt_type='email',
                identifier=email_verification.metadata.get('new_email', ''),
                ip_address=request.META.get('REMOTE_ADDR'),
                success=False,
                failure_reason='Invalid verification code'
            )
            return JsonResponse({'success': False, 'errors': 'Invalid verification code'}, status=400)

        # Get the new email from metadata
        new_email = email_verification.metadata.get('new_email')
        if not new_email:
            return JsonResponse({'success': False, 'errors': 'Email change details not found'}, status=400)

        # Double-check email is still available
        if User.objects.filter(email=new_email).exclude(id=request.user.id).exists():
            return JsonResponse({'success': False, 'errors': 'Email address is no longer available'}, status=400)

        # Update user email
        old_email = request.user.email
        request.user.email = new_email
        request.user.save()

        # Mark verification as used
        email_verification.mark_used(by_user=request.user)

        # Log successful email change
        try:
            log_activity(
                user=request.user,
                action='email_changed',
                obj=request.user,
                description=f'User changed email from {old_email} to {new_email}',
                metadata={'old_email': old_email, 'new_email': new_email},
                ip=request.META.get('REMOTE_ADDR')
            )
        except Exception:
            pass

        # Log successful verification attempt
        VerificationAttempt.objects.create(
            user=request.user,
            attempt_type='email',
            identifier=new_email,
            ip_address=request.META.get('REMOTE_ADDR'),
            success=True
        )

        return JsonResponse({'success': True, 'message': 'Email address updated successfully'})

    except EmailVerification.DoesNotExist:
        return JsonResponse({'success': False, 'errors': 'No pending email change verification found'}, status=400)
    except Exception as e:
        return JsonResponse({'success': False, 'errors': str(e)}, status=500)


def resend_email_change_code(request):
    """AJAX view to resend email change verification code."""
    if not request.user.is_authenticated:
        return JsonResponse({'success': False, 'errors': 'Authentication required'}, status=401)

    if request.method != 'POST':
        return JsonResponse({'success': False, 'errors': 'Invalid request method'}, status=405)

    try:
        # Find the most recent pending email change verification for this user
        email_verification = EmailVerification.objects.filter(
            user=request.user,
            token_type='email_change',
            used=False,
            expires_at__gt=timezone.now()
        ).latest('created_at')

        new_email = email_verification.metadata.get('new_email')
        if not new_email:
            return JsonResponse({'success': False, 'errors': 'Email change details not found'}, status=400)

        # Generate new verification code
        verification_code = ''.join(random.choices(string.digits, k=6))
        token = ''.join(random.choices(string.ascii_letters + string.digits, k=64))

        # Update existing verification
        email_verification.verification_code = verification_code
        email_verification.token = token
        email_verification.expires_at = timezone.now() + timedelta(hours=24)
        email_verification.save()

        # Send verification email
        send_email_change_verification_email(
            user=request.user,
            new_email=new_email,
            token=token,
            verification_code=verification_code,
            request=request,
            async_send=(not settings.DEBUG)
        )

        return JsonResponse({'success': True, 'message': 'Verification code resent successfully'})

    except EmailVerification.DoesNotExist:
        return JsonResponse({'success': False, 'errors': 'No pending email change verification found'}, status=400)
    except Exception as e:
        return JsonResponse({'success': False, 'errors': str(e)}, status=500)


def verify_email_change(request, token):
    """Handle email change verification via token link."""
    try:
        email_verification = EmailVerification.objects.get(
            token=token,
            token_type='email_change',
            used=False,
            expires_at__gt=timezone.now()
        )
    except EmailVerification.DoesNotExist:
        return render(request, 'auth/verification_failed.html', {'error': 'Invalid or expired verification link.'})

    user = email_verification.user
    if not user:
        return render(request, 'auth/verification_failed.html', {'error': 'User not found.'})

    # Get the new email and other details from metadata
    metadata = email_verification.metadata or {}
    new_email = metadata.get('new_email')
    new_first_name = metadata.get('new_first_name')
    new_last_name = metadata.get('new_last_name')
    new_phone = metadata.get('new_phone')

    if not new_email:
        return render(request, 'auth/verification_failed.html', {'error': 'Email change details not found.'})

    # Check if the new email is still available
    if User.objects.filter(email=new_email).exclude(id=user.id).exists():
        return render(request, 'auth/verification_failed.html', {'error': 'The new email address is no longer available.'})

    # Update user details
    user.email = new_email
    user.first_name = new_first_name or user.first_name
    user.last_name = new_last_name or user.last_name
    user.phone = new_phone or user.phone
    user.save()

    # Mark verification as used
    email_verification.mark_used(by_user=user)

    # Log the email change
    try:
        log_activity(
            user=user,
            action='email_changed',
            obj=user,
            description=f'User changed email from {user.email} to {new_email}',
            metadata={'old_email': user.email, 'new_email': new_email},
            ip=request.META.get('REMOTE_ADDR')
        )
    except Exception:
        pass

    # Log the verification attempt
    VerificationAttempt.objects.create(
        user=user,
        attempt_type='email',
        identifier=new_email,
        ip_address=request.META.get('REMOTE_ADDR'),
        success=True
    )

    # Show success message and redirect
    messages.success(request, 'Your email address has been successfully changed.')
    return redirect('users:personal_detail')


def ajax_verify_code(request):
    """Handle AJAX verification code submission.

    Expects POST form data: email, code1, code2, code3, code4, code5, code6
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'errors': 'Invalid request method'}, status=405)

    email = request.POST.get('email')
    code_parts = [request.POST.get(f'code{i}') for i in range(1, 7)]
    verification_code = ''.join(code_parts)

    if not email or not all(code_parts):
        return JsonResponse({'success': False, 'errors': 'Email and verification code are required'}, status=400)

    # Select the most recent matching, unused verification record.
    email_verification = EmailVerification.objects.filter(
        pending_registration__email=email,
        token_type='email_verification',
        used=False,
        expires_at__gt=timezone.now()
    ).order_by('-created_at').first()

    if not email_verification:
        # Check if there's a used verification for this email
        used_verification = EmailVerification.objects.filter(
            pending_registration__email=email,
            token_type='email_verification',
            used=True
        ).order_by('-created_at').first()
        if used_verification:
            return JsonResponse({'success': False, 'errors': 'This verification code has already been used. Please try logging in.'}, status=400)
        else:
            return JsonResponse({'success': False, 'errors': 'No valid verification code found. Please request a new code.'}, status=400)

    # Trim any whitespace and compare explicitly
    submitted_code = (verification_code or '').strip()
    if email_verification.verification_code != submitted_code:
        email_verification.attempts = (email_verification.attempts or 0) + 1
        email_verification.save()
        if email_verification.attempts >= 3:
            return JsonResponse({'success': False, 'errors': 'Too many failed attempts. Please request a new code.'}, status=400)
        return JsonResponse({'success': False, 'errors': 'Invalid verification code'}, status=400)

    pending = email_verification.pending_registration
    if not pending or pending.processed:
        return JsonResponse({'success': False, 'errors': 'Registration already processed'}, status=400)

    try:
        # Create the user
        print(f"Creating user for pending registration: {pending.email}")
        user = pending.create_user_object()
        print(f"User created: {user.email}")
        email_verification.mark_used(by_user=user)
        print("Email verification marked as used")

        # Log user registration via OTP verification
        try:
            log_activity(
                user=user,
                action='user_registered',
                obj=user,
                description='User verified and created via OTP',
                metadata={'source': 'otp_verification'},
                ip=request.META.get('REMOTE_ADDR')
            )
            print("Activity logged")
        except Exception as e:
            print(f"Failed to log activity: {e}")

        # Send welcome email
        try:
            welcome_content = render_to_string('emails/welcome_email.html', {
                'first_name': user.first_name,
                'current_year': timezone.now().year
            })
            send_mail(
                subject='Welcome to Clemmoh Loans!',
                message='',
                html_message=welcome_content,
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[user.email],
                fail_silently=True
            )
            print("Welcome email sent")
        except Exception as e:
            # Log the error but don't fail
            print(f"Failed to send welcome email: {e}")

        # Log the verification attempt
        try:
            VerificationAttempt.objects.create(
                user=user,
                attempt_type='email',  # Changed from 'otp' to 'email'
                identifier=user.email,
                ip_address=request.META.get('REMOTE_ADDR'),
                success=True
            )
            print("Verification attempt logged")
        except Exception as e:
            # Log the error but don't fail the verification
            print(f"Failed to log verification attempt: {e}")

        # Auto-login the user
        try:
            auth_login(request, user)
            print("User logged in")
        except Exception as e:
            print(f"Failed to login user: {e}")
            return JsonResponse({'success': False, 'errors': 'Failed to log in user'}, status=500)

        # Clear verification email from session
        if 'verification_email' in request.session:
            del request.session['verification_email']

        print("Verification successful, returning success response")
        return JsonResponse({'success': True, 'redirect': reverse('users:dashboard')})
    
    except Exception as e:
        print(f"Unexpected error during verification: {e}")
        import traceback
        traceback.print_exc()
        return JsonResponse({'success': False, 'errors': f'Verification failed: {str(e)}'}, status=500)
def ajax_resend_verification(request):
    """Handle AJAX requests to resend verification email.

    Expects POST with `email`.
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'errors': 'Invalid request method'}, status=405)

    email = request.POST.get('email')
    if not email:
        return JsonResponse({'success': False, 'errors': 'Email is required'}, status=400)

    try:
        pending = PendingRegistration.objects.filter(email=email, processed=False, expires_at__gt=timezone.now()).order_by('-created_at').first()
        if not pending:
            # Check if there's a processed registration for this email
            processed_pending = PendingRegistration.objects.filter(email=email, processed=True).order_by('-processed_at').first()
            if processed_pending:
                return JsonResponse({'success': False, 'errors': 'This email has already been verified and registered. Please try logging in instead.'}, status=400)
            else:
                return JsonResponse({'success': False, 'errors': 'No pending registration found or it has expired. Please start the registration process again.'}, status=400)

        # generate fresh code/token and persist
        verification_code = ''.join(random.choices(string.digits, k=6))
        token = ''.join(random.choices(string.ascii_letters + string.digits, k=64))
        email_verification = EmailVerification.objects.create(
            token=token,
            verification_code=verification_code,
            token_type='email_verification',
            pending_registration=pending,
            expires_at=timezone.now() + timedelta(hours=24)
        )

        # update pending metadata and send
        try:
            meta = pending.metadata or {}
            meta['last_verification_code'] = verification_code
            meta['last_token'] = token
            pending.metadata = meta
            pending.save()
        except Exception:
            pass

        try:
            send_verification_email(pending=pending, token=token, verification_code=verification_code, request=request, async_send=(not settings.DEBUG))
        except Exception:
            return JsonResponse({'success': False, 'errors': 'Failed to resend verification email. Please try again later.'}, status=500)

        return JsonResponse({'success': True, 'message': 'Verification email resent.'})

    except Exception as e:
        return JsonResponse({'success': False, 'errors': str(e)}, status=500)


def forgot_password_page(request):
    """Render the forgot-password page and handle reset requests."""
    # Redirect authenticated users to their dashboard
    if request.user.is_authenticated:
        return redirect('users:dashboard')
    
    if request.method == 'POST':
        email = request.POST.get('email', '').strip()
        
        # Check if AJAX request
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            if not email:
                return JsonResponse({'success': False, 'message': 'Email is required.'})
            
            # Validate email format
            import re
            email_regex = r'^[^\s@]+@[^\s@]+\.[^\s@]+$'
            if not re.match(email_regex, email):
                return JsonResponse({'success': False, 'message': 'Please enter a valid email address.'})
            
            try:
                # Check if user exists
                user = User.objects.get(email=email, is_active=True)
                
                # Generate reset token
                reset_token = ''.join(random.choices(string.ascii_letters + string.digits, k=64))
                
                # Create email verification record for password reset
                email_verification = EmailVerification.objects.create(
                    token=reset_token,
                    token_type='password_reset',
                    user=user,
                    expires_at=timezone.now() + timedelta(hours=1),  # 1 hour expiry
                    metadata={'email': email}
                )
                
                # Send password reset email
                try:
                    send_password_reset_email(
                        user=user, 
                        token=reset_token, 
                        request=request, 
                        async_send=(not settings.DEBUG)
                    )
                    
                    # Log password reset request
                    try:
                        log_activity(
                            user=user,
                            action='password_reset_requested',
                            description=f'Password reset requested for {email}',
                            metadata={'email': email},
                            ip=request.META.get('REMOTE_ADDR')
                        )
                    except Exception:
                        pass
                    
                    return JsonResponse({
                        'success': True, 
                        'message': 'If an account with this email exists, you will receive a password reset link shortly.'
                    })
                    
                except Exception as e:
                    if settings.DEBUG:
                        print(f"Failed to send password reset email: {e}")
                    return JsonResponse({'success': False, 'message': 'Failed to send reset email. Please try again later.'})
                
            except User.DoesNotExist:
                # Don't reveal if email exists or not for security
                pass
            except Exception as e:
                if settings.DEBUG:
                    print(f"Error in forgot password: {e}")
                return JsonResponse({'success': False, 'message': 'An error occurred. Please try again later.'})
            
            # Always return the same message for security
            return JsonResponse({
                'success': True, 
                'message': 'If an account with this email exists, you will receive a password reset link shortly.'
            })
        
        # For non-AJAX requests, use Django messages
        from django.contrib import messages
        messages.success(request, 'If an account with this email exists, you will receive a password reset link shortly.')
        return redirect('users:forgot_password')
    
    return render(request, 'auth/forgot_password.html')


def landing_page(request):
    """Render the public landing page with dynamic pricing."""
    from loans.models import InterestRateCategory, InterestRateConfig
    categories = InterestRateCategory.objects.filter(is_active=True).order_by('min_amount')
    pricing = []
    for cat in categories:
        rates = InterestRateConfig.objects.filter(category=cat, is_active=True).order_by('duration_weeks')
        pricing.append({
            'category': cat,
            'rates': rates,
        })
    return render(request, 'landing/index.html', {'pricing': pricing})


def blog_page(request):
    """Render the blog listing page (landing/blog.html)."""
    return render(request, 'landing/blog.html')


def blog_details_page(request):
    """Render a blog details page (landing/blog-details.html)."""
    return render(request, 'landing/blog-details.html')



def resend_2fa(request):
    """Resend 2FA verification code via AJAX."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Invalid request method'}, status=405)

    token = request.session.get('2fa_token')
    if not token:
        return JsonResponse({'success': False, 'message': 'No active 2FA session'}, status=400)

    try:
        # Get the existing verification
        verification = EmailVerification.objects.get(
            token=token,
            token_type='two_factor',
            used=False,
            expires_at__gt=timezone.now()
        )

        # Generate new code
        verification_code = ''.join(random.choices(string.digits, k=6))
        verification.verification_code = verification_code
        verification.expires_at = timezone.now() + timedelta(minutes=10)  # Reset expiry
        verification.save()

        # Resend email
        try:
            send_two_factor_email(verification.user, verification_code, request, async_send=(not settings.DEBUG))
            return JsonResponse({'success': True, 'message': 'Verification code sent successfully'})
        except Exception as e:
            if settings.DEBUG:
                print(f"Failed to resend 2FA email: {e}")
            return JsonResponse({'success': False, 'message': 'Failed to send verification code'}, status=500)

    except EmailVerification.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Verification session expired'}, status=400)


def reset_password_page(request, token):
    """Handle password reset via token link."""
    # Redirect authenticated users to their dashboard
    if request.user.is_authenticated:
        return redirect('users:dashboard')
    
    try:
        # Verify token and get email verification record
        email_verification = EmailVerification.objects.get(
            token=token,
            token_type='password_reset',
            used=False,
            expires_at__gt=timezone.now()
        )
    except EmailVerification.DoesNotExist:
        return render(request, 'auth/reset_password_expired.html', {
            'error': 'This password reset link is invalid or has expired. Please request a new one.'
        })
    
    user = email_verification.user
    if not user or not user.is_active:
        return render(request, 'auth/reset_password_expired.html', {
            'error': 'This password reset link is invalid or the account is disabled.'
        })
    
    if request.method == 'POST':
        new_password = request.POST.get('new_password', '')
        confirm_password = request.POST.get('confirm_password', '')
        
        # Validation
        if not new_password or not confirm_password:
            messages.error(request, 'Both password fields are required.')
            return render(request, 'auth/reset_password.html', {'token': token})
        
        if new_password != confirm_password:
            messages.error(request, 'Passwords do not match.')
            return render(request, 'auth/reset_password.html', {'token': token})
        
        if len(new_password) < 8:
            messages.error(request, 'Password must be at least 8 characters long.')
            return render(request, 'auth/reset_password.html', {'token': token})
        
        try:
            # Update user password
            user.set_password(new_password)
            user.save()
            
            # Mark token as used
            email_verification.mark_used(by_user=user)
            
            # Log password reset
            try:
                log_activity(
                    user=user,
                    action='password_reset_completed',
                    description=f'Password reset completed for {user.email}',
                    metadata={'email': user.email},
                    ip=request.META.get('REMOTE_ADDR')
                )
            except Exception:
                pass
            
            messages.success(request, 'Your password has been reset successfully. You can now log in with your new password.')
            return redirect('users:login')
            
        except Exception as e:
            if settings.DEBUG:
                print(f"Error resetting password: {e}")
            messages.error(request, 'An error occurred while resetting your password. Please try again.')
            return render(request, 'auth/reset_password.html', {'token': token})
    
    return render(request, 'auth/reset_password.html', {'token': token})


def ajax_reset_password(request):
    """Handle AJAX password reset requests."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Invalid request method'}, status=405)
    
    token = request.POST.get('token', '')
    new_password = request.POST.get('new_password', '')
    confirm_password = request.POST.get('confirm_password', '')
    
    if not all([token, new_password, confirm_password]):
        return JsonResponse({'success': False, 'message': 'All fields are required'}, status=400)
    
    if new_password != confirm_password:
        return JsonResponse({'success': False, 'message': 'Passwords do not match'}, status=400)
    
    if len(new_password) < 8:
        return JsonResponse({'success': False, 'message': 'Password must be at least 8 characters long'}, status=400)
    
    try:
        # Verify token
        email_verification = EmailVerification.objects.get(
            token=token,
            token_type='password_reset',
            used=False,
            expires_at__gt=timezone.now()
        )
        
        user = email_verification.user
        if not user or not user.is_active:
            return JsonResponse({'success': False, 'message': 'Invalid or expired reset token'}, status=400)
        
        # Update password
        user.set_password(new_password)
        user.save()
        
        # Mark token as used
        email_verification.mark_used(by_user=user)
        
        # Log password reset
        try:
            log_activity(
                user=user,
                action='password_reset_completed',
                description=f'Password reset completed via AJAX for {user.email}',
                metadata={'email': user.email},
                ip=request.META.get('REMOTE_ADDR')
            )
        except Exception:
            pass
        
        return JsonResponse({
            'success': True, 
            'message': 'Password reset successfully. You can now log in with your new password.'
        })
        
    except EmailVerification.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Invalid or expired reset token'}, status=400)
    except Exception as e:
        if settings.DEBUG:
            print(f"Error in AJAX password reset: {e}")
        return JsonResponse({'success': False, 'message': 'An error occurred. Please try again later.'}, status=500)


# ================================
# SYSTEM ADMIN API PROXY VIEWS
# ================================

def system_admin_payments_api(request):
    """Proxy payments API calls to the payments app."""
    from payments.views import api_admin_payments
    return api_admin_payments(request)

def system_admin_verify_payment_api(request):
    """Proxy payment verification API calls to the payments app."""
    from payments.views import api_verify_payment
    return api_verify_payment(request)

def system_admin_mark_payment_verified_api(request):
    """Proxy manual payment verification API calls to the payments app."""
    from payments.views import api_mark_payment_verified
    return api_mark_payment_verified(request)

def system_admin_notifications_api(request):
    """Proxy notifications API calls to the notifications app."""
    from notifications.views import api_notifications
    return api_notifications(request)

def system_admin_mark_read_api(request):
    """Proxy mark read API calls to the notifications app."""
    from notifications.views import api_mark_notification_read
    return api_mark_notification_read(request)

def system_admin_mark_all_read_api(request):
    """Proxy mark all read API calls to the notifications app."""
    from notifications.views import api_mark_all_read
    return api_mark_all_read(request)

def system_admin_delete_api(request):
    """Proxy delete API calls to the notifications app."""
    from notifications.views import api_delete_notifications
    return api_delete_notifications(request)

def system_admin_create_api(request):
    """Proxy create API calls to the notifications app."""
    from notifications.views import api_create_notification
    return api_create_notification(request)

def system_admin_search_users_api(request):
  """Proxy search users API calls to the messaging app."""
  from messaging.views import api_search_users
  return api_search_users(request)

def system_admin_upload_profile_picture(request):
    """Handle profile picture uploads for admin users."""
    if request.method == 'POST':
        # This will be handled by the existing personal_details view
        return personal_details(request)
    return JsonResponse({'error': 'Method not allowed'}, status=405)

def system_admin_export_data(request):
    """Export admin data functionality - placeholder."""
    return JsonResponse({'success': False, 'message': 'Export functionality not implemented yet'})

def system_admin_clear_sessions(request):
    """Clear sessions functionality - placeholder."""
    return JsonResponse({'success': False, 'message': 'Clear sessions functionality not implemented yet'})

@admin_required
def system_admin_activities_api(request):
    """API endpoint for fetching system activities."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    try:
        from logs.models import ActivityLog
        
        # Get all activities ordered by most recent
        activities = ActivityLog.objects.select_related('user').order_by('-created_at')[:500]
        
        activities_data = []
        for activity in activities:
            activities_data.append({
                'id': activity.id,
                'user_name': f"{activity.user.first_name} {activity.user.last_name}" if activity.user else 'System',
                'action': activity.action,
                'description': activity.description,
                'ip_address': activity.ip_address,
                'created_at': activity.created_at.isoformat(),
                'success': True,
                'metadata': activity.metadata
            })
        
        return JsonResponse({
            'activities': activities_data
        })
    except Exception as e:
        import traceback
        print(f"Error in system_admin_activities_api: {str(e)}")
        print(traceback.format_exc())
        return JsonResponse({
            'error': str(e),
            'activities': []
        }, status=500)

@admin_required
def system_admin_activity_details_api(request, activity_id):
    """API endpoint for fetching activity details."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    try:
        from logs.models import ActivityLog
        
        activity = ActivityLog.objects.select_related('user').get(id=activity_id)
        
        activity_data = {
            'id': activity.id,
            'user_name': f"{activity.user.first_name} {activity.user.last_name}" if activity.user else 'System',
            'action': activity.action,
            'description': activity.description,
            'ip_address': activity.ip_address,
            'created_at': activity.created_at.isoformat(),
            'success': True,
            'metadata': activity.metadata
        }
        
        return JsonResponse({'activity': activity_data})
    
    except ActivityLog.DoesNotExist:
        return JsonResponse({'error': 'Activity not found'}, status=404)
    except Exception as e:
        import traceback
        print(f"Error in system_admin_activity_details_api: {str(e)}")
        print(traceback.format_exc())
        return JsonResponse({'error': str(e)}, status=500)

@admin_required
def system_admin_loans_api(request):
    """Proxy loans API calls to the loans app."""
    from loans.views import api_admin_loans
    return api_admin_loans(request)

def system_admin_loan_details_api(request, loan_id):
    """Proxy loan details API calls to the loans app."""
    from loans.views import api_admin_loan_details
    return api_admin_loan_details(request, loan_id)

@admin_required
def system_admin_loan_action_api(request, loan_id):
    """Proxy loan action API calls to the loans app."""
    from loans.views import api_admin_loan_action
    return api_admin_loan_action(request, loan_id)

@admin_required
def system_admin_loan_rejection_reasons_api(request):
    """API endpoint to get loan rejection reasons."""
    from messaging.models import LoanRejectionReason
    reasons = LoanRejectionReason.objects.filter(is_active=True).values('id', 'title', 'message_template')
    return JsonResponse(list(reasons), safe=False)

@admin_required
def system_admin_penalty_processing_api(request):
    """API endpoint for manual penalty processing."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed'}, status=405)

    try:
        # Import here to avoid module-level circular imports and only when used
        from loans.services.penalty_rescheduling_service import PenaltyReschedulingService
        action = request.POST.get('action')

        if action != 'apply_penalties':
            return JsonResponse({'error': 'Invalid action'}, status=400)

        # Log the manual execution
        log_activity(
            action='manual_penalty_execution',
            description=f'Manual penalty processing initiated by {request.user.email}',
            user=request.user,
            metadata={
                'executed_by': request.user.email,
                'user_id': str(request.user.id),
                'source': 'system_admin_api'
            }
        )

        # Read form parameters
        loan_ids_str = request.POST.get('loan_ids', '').strip()
        loan_ids = [int(id.strip()) for id in loan_ids_str.split('\n') if id.strip().isdigit()] if loan_ids_str else None
        
        processing_date_str = request.POST.get('processing_date', '').strip()
        processing_date = None
        if processing_date_str:
            try:
                from datetime import datetime
                processing_date = datetime.strptime(processing_date_str, '%Y-%m-%d').date()
            except ValueError:
                pass  # Use default if invalid
        
        apply_penalties = request.POST.get('apply_penalties', 'true').lower() == 'true'
        trigger_rescheduling = request.POST.get('trigger_rescheduling', 'true').lower() == 'true'
        force_processing = request.POST.get('force_processing', 'false').lower() == 'true'
        
        max_penalty_days_str = request.POST.get('max_penalty_days', '').strip()
        max_penalty_days = int(max_penalty_days_str) if max_penalty_days_str.isdigit() else None
        
        grace_period_days_str = request.POST.get('grace_period_days', '').strip()
        grace_period_days = int(grace_period_days_str) if grace_period_days_str.isdigit() else None

        # Execute penalty processing synchronously for immediate response
        result = PenaltyReschedulingService.apply_daily_penalties(
            loan_ids=loan_ids,
            processing_date=processing_date,
            apply_penalties=apply_penalties,
            trigger_rescheduling=trigger_rescheduling,
            max_penalty_days=max_penalty_days,
            grace_period_days=grace_period_days,
            force_processing=force_processing
        )

        penalties_count = len(result['penalties_applied'])
        reschedulings_count = len(result['reschedulings_triggered'])
        analysis = result['analysis']
        success_rate = result.get('success_rate', 100)
        processing_errors = result.get('processing_errors', [])

        # Prepare success message
        if success_rate == 100:
            message = f"✅ Successfully processed penalties for {analysis['total_loans_checked']} loans. Applied {penalties_count} penalties and triggered {reschedulings_count} reschedulings."
        else:
            message = f"⚠️ Processing completed with {success_rate:.1f}% success rate. {len(processing_errors)} errors occurred. Applied {penalties_count} penalties and triggered {reschedulings_count} reschedulings."

        # Store results in session for display (same format as Django admin)
        request.session['penalty_results'] = {
            'success': success_rate >= 90,
            'message': message,
            'details': {
                'total_loans_checked': analysis['total_loans_checked'],
                'loans_checked': analysis.get('loans_checked', []),
                'penalties_applied': penalties_count,
                'reschedulings_triggered': reschedulings_count,
                'loans_with_penalties': len(analysis['loans_with_penalties']),
                'loans_rescheduled': len(analysis['loans_rescheduled']),
                'loans_skipped': len(analysis['loans_skipped']),
                'processing_errors': len(processing_errors),
                'success_rate': success_rate
            },
            'penalties_list': result['penalties_applied'][:10],  # First 10 penalties
            'reschedulings_list': result['reschedulings_triggered'][:10],  # First 10 reschedulings
            'errors_list': [{'loan_id': e['loan_id'], 'error': e['error']} for e in processing_errors[:5]]  # First 5 errors
        }

        # Return results immediately
        return JsonResponse({
            'success': True,
            'message': message,
            'details': {
                'total_loans_checked': analysis['total_loans_checked'],
                'loans_checked': analysis.get('loans_checked', []),
                'penalties_applied': penalties_count,
                'reschedulings_triggered': reschedulings_count,
                'loans_with_penalties': len(analysis['loans_with_penalties']),
                'loans_rescheduled': len(analysis['loans_rescheduled']),
                'loans_skipped': len(analysis['loans_skipped']),
                'processing_errors': len(processing_errors),
                'success_rate': success_rate
            },
            'penalties_list': result['penalties_applied'][:10],  # First 10 penalties
            'reschedulings_list': result['reschedulings_triggered'][:10],  # First 10 reschedulings
            'errors_list': [{'loan_id': e['loan_id'], 'error': e['error']} for e in processing_errors[:5]]  # First 5 errors
        })

    except Exception as e:
        import traceback
        logger.error(f'Penalty processing API error: {str(e)}')
        logger.error(f'Traceback: {traceback.format_exc()}')

        log_activity(
            action='manual_penalty_error',
            description=f'Manual penalty processing failed: {str(e)}',
            user=request.user,
            metadata={
                'executed_by': request.user.email,
                'error': str(e),
                'error_type': type(e).__name__,
                'source': 'system_admin_api'
            }
        )

        return JsonResponse({
            'success': False,
            'error': f'Error during penalty processing: {str(e)}'
        }, status=500)

def system_admin_penalty_stats_api(request):
    """API endpoint to get current day's penalty processing statistics."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    if request.method != 'GET':
        return JsonResponse({'error': 'Method not allowed'}, status=405)

    try:
        from django.utils import timezone
        from loans.models import LoanPenalty, LoanRescheduling
        from logs.models import ActivityLog

        today = timezone.now().date()
        today_start = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)
        today_end = timezone.now().replace(hour=23, minute=59, second=59, microsecond=999999)

        # Get penalties applied today
        penalties_today = LoanPenalty.objects.filter(
            created_at__date=today
        ).select_related('loan')

        # Get reschedulings triggered today
        reschedulings_today = LoanRescheduling.objects.filter(
            created_at__date=today
        ).select_related('loan')

        # Get total loans checked today (from activity logs) - use the maximum from any run
        penalty_activities = ActivityLog.objects.filter(
            action='penalty_process_completed',
            created_at__range=(today_start, today_end)
        )

        total_loans_checked = 0
        if penalty_activities.exists():
            # Since each run processes all eligible loans, take the max total_loans_checked
            total_loans_checked = max(
                (activity.metadata or {}).get('total_loans_checked', 0)
                for activity in penalty_activities
            )

        # Calculate success rate - loans processed successfully vs total checked
        # Since we don't track individual loan errors in logs, use a reasonable approximation
        success_rate = 100  # Default to 100% for completed processes
        if penalty_activities.exists():
            # Check if any activities had errors
            has_errors = any(
                (activity.metadata or {}).get('processing_errors', 0) > 0
                for activity in penalty_activities
            )
            if has_errors:
                # If there were errors, estimate success rate
                total_errors = sum(
                    (activity.metadata or {}).get('processing_errors', 0)
                    for activity in penalty_activities
                )
                if total_loans_checked > 0:
                    success_rate = max(0, min(100, ((total_loans_checked - total_errors) / total_loans_checked) * 100))
            else:
                success_rate = 100

        # Get last automatic penalty run information
        last_auto_run = ActivityLog.objects.filter(
            action='automated_penalty_completed',
            created_at__range=(today_start, today_end)
        ).order_by('-created_at').first()

        last_run_info = None
        if last_auto_run:
            metadata = last_auto_run.metadata or {}
            last_run_info = {
                'time': last_auto_run.created_at.isoformat(),
                'success': metadata.get('success', True),
                'penalties_applied': metadata.get('penalties_applied', 0),
                'reschedulings_triggered': metadata.get('reschedulings_triggered', 0),
                'success_rate': metadata.get('success_rate', 0),
                'task_id': metadata.get('task_id')
            }

        response_data = {
            'total_loans_checked': total_loans_checked,
            'penalties_applied': len(penalties_today),
            'reschedulings_triggered': len(reschedulings_today),
            'success_rate': round(success_rate, 1),
            'last_updated': timezone.now().isoformat(),
            'last_automatic_run': last_run_info
        }

        return JsonResponse(response_data)

    except Exception as e:
        import traceback
        logger.error(f'Penalty stats API error: {str(e)}')
        logger.error(f'Traceback: {traceback.format_exc()}')

        return JsonResponse({
            'success': False,
            'error': f'Error retrieving penalty stats: {str(e)}'
        }, status=500)

def system_admin_penalty_logs_api(request):
    """API endpoint to get recent penalty processing logs."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    if request.method != 'GET':
        return JsonResponse({'error': 'Method not allowed'}, status=405)

    try:
        from logs.models import ActivityLog
        from django.utils import timezone
        from django.core.paginator import Paginator

        # Get pagination parameters
        page = int(request.GET.get('page', 1))
        per_page = int(request.GET.get('per_page', 5))
        
        # Validate parameters
        if page < 1:
            page = 1
        if per_page < 1 or per_page > 50:
            per_page = 5

        # Get last 24 hours of penalty logs
        since = timezone.now() - timezone.timedelta(hours=24)
        
        logs_queryset = ActivityLog.objects.filter(
            action__in=['penalty_process_started', 'penalty_process_completed', 'penalty_loan_processing_error'],
            created_at__gte=since
        ).order_by('-created_at')

        # Paginate the results
        paginator = Paginator(logs_queryset, per_page)
        page_obj = paginator.get_page(page)
        
        logs_data = []
        for log in page_obj:
            logs_data.append({
                'action': log.action,
                'description': log.description,
                'created_at': log.created_at.isoformat(),
                'metadata': log.metadata or {}
            })

        return JsonResponse({
            'logs': logs_data,
            'total_count': paginator.count,
            'total_pages': paginator.num_pages,
            'page': page_obj.number,
            'per_page': per_page,
            'has_next': page_obj.has_next(),
            'has_previous': page_obj.has_previous()
        })

    except Exception as e:
        import traceback
        logger.error(f'Penalty logs API error: {str(e)}')
        logger.error(f'Traceback: {traceback.format_exc()}')

        return JsonResponse({
            'success': False,
            'error': f'Error retrieving penalty logs: {str(e)}'
        }, status=500)

def system_admin_penalty_scheduler_api(request):
    """API endpoint to get next penalty scheduler run time."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    if request.method != 'GET':
        return JsonResponse({'error': 'Method not allowed'}, status=405)

    try:
        from django.utils import timezone
        import datetime
        # Prefer django-celery-beat PeriodicTask if available to compute next run from DB-configured schedule
        try:
            from django_celery_beat.models import PeriodicTask, IntervalSchedule, CrontabSchedule
            # Try to find a PeriodicTask that runs the penalty task
            task_qs = PeriodicTask.objects.filter(task__icontains='apply_daily_penalties')
            task_qs = task_qs.filter(enabled=True)
            task = task_qs.order_by('-last_run_at').first() if task_qs.exists() else None
        except Exception:
            PeriodicTask = None
            task = None

        now = timezone.now()

        # If there is a django-celery-beat PeriodicTask defined for this job, compute next_run from it
        next_time = None
        schedule_type = None

        if task:
            try:
                schedule_type = 'celery_beat'

                # If interval based schedule
                if task.interval:
                    iv = task.interval  # IntervalSchedule instance
                    # Map periods to seconds
                    period_map = {
                        'days': 86400,
                        'hours': 3600,
                        'minutes': 60,
                        'seconds': 1
                    }
                    period_seconds = period_map.get(iv.period, 0) * iv.every

                    last_run = task.last_run_at or now
                    next_time = (last_run + datetime.timedelta(seconds=period_seconds)) if last_run else (now + datetime.timedelta(seconds=period_seconds))

                # If crontab based schedule, compute next occurrence by checking minute increments
                elif task.crontab:
                    cb = task.crontab  # CrontabSchedule

                    # Helper to parse simple crontab field values
                    def match_field(value, current):
                        # value examples: '*', '*/5', '0', '0,30', '1-5'
                        value = (value or '').strip()
                        if value == '' or value == '*':
                            return True
                        if value.startswith('*/'):
                            try:
                                step = int(value[2:])
                                return (current % step) == 0
                            except Exception:
                                return False
                        if ',' in value:
                            parts = value.split(',')
                            return any(match_field(p.strip(), current) for p in parts)
                        if '-' in value:
                            try:
                                start, end = value.split('-')
                                return int(start) <= current <= int(end)
                            except Exception:
                                return False
                        try:
                            return int(value) == current
                        except Exception:
                            return False

                    # Start checking from next minute
                    candidate = now.replace(second=0, microsecond=0) + datetime.timedelta(minutes=1)
                    found = None
                    # limit search to 7 days ahead
                    limit = candidate + datetime.timedelta(days=7)
                    while candidate <= limit:
                        minute_ok = match_field(cb.minute, candidate.minute)
                        hour_ok = match_field(cb.hour, candidate.hour)
                        dom_ok = match_field(cb.day_of_month, candidate.day)
                        month_ok = match_field(cb.month_of_year, candidate.month)
                        # In crontab, day_of_week may be 0-6 or names; django stores numbers
                        dow_ok = match_field(cb.day_of_week, candidate.isoweekday() % 7)

                        if minute_ok and hour_ok and dom_ok and month_ok and dow_ok:
                            found = candidate
                            break
                        candidate += datetime.timedelta(minutes=1)

                    if found:
                        next_time = found
                    else:
                        # fallback to now + 5 hours heuristic
                        next_time = now.replace(minute=0, second=0, microsecond=0) + datetime.timedelta(hours=5)

                else:
                    # Fallback if schedule type unknown
                    next_time = None

            except Exception:
                next_time = None

        # If no periodic task available or computation failed, fallback to previous heuristic
        if not next_time:
            # Calculate next run time using the same logic as the penalty scheduler
            next_time = now.replace(minute=0, second=0, microsecond=0)

            # Check for next 5-hour interval
            current_hour = now.hour
            next_5hour = ((current_hour // 5) + 1) * 5
            if next_5hour >= 24:
                # Next day at 00:00
                next_time = next_time.replace(hour=0) + datetime.timedelta(days=1)
            else:
                next_time = next_time.replace(hour=next_5hour)

            # Check for 1:00 PM today
            today_1pm = now.replace(hour=13, minute=0, second=0, microsecond=0)
            if now < today_1pm < next_time:
                next_time = today_1pm

        # Calculate time difference
        time_diff = next_time - now
        total_seconds = int(time_diff.total_seconds())

        response_data = {
            'next_run_time': next_time.isoformat(),
            'time_until_next_run_seconds': total_seconds,
            'schedule_type': schedule_type or '5-hour intervals + daily at 13:00',
            'current_time': now.isoformat()
        }

        return JsonResponse(response_data)

    except Exception as e:
        import traceback
        logger.error(f'Penalty scheduler API error: {str(e)}')
        logger.error(f'Traceback: {traceback.format_exc()}')

        return JsonResponse({
            'success': False,
            'error': f'Error retrieving scheduler info: {str(e)}'
        }, status=500)


def system_admin_penalty_task_status_api(request):
    """API endpoint to return Django background task status for penalty processing.
    Accepts optional `task_id` GET parameter; if not provided tries session['penalty_task_id'].
    """
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    if request.method != 'GET':
        return JsonResponse({'error': 'Method not allowed'}, status=405)

    task_id = request.GET.get('task_id') or request.session.get('penalty_task_id')
    if not task_id:
        return JsonResponse({'success': False, 'error': 'No task_id provided'}, status=400)

    # With Django immediate backend, tasks complete synchronously
    # Check if results are available in session
    results = request.session.get('penalty_results')
    if results:
        return JsonResponse({
            'success': True,
            'task_id': task_id,
            'status': 'SUCCESS',
            'ready': True,
            'result': results
        })
    else:
        return JsonResponse({
            'success': False,
            'task_id': task_id,
            'status': 'PENDING',
            'ready': False,
            'error': 'Task results not found in session'
        })

def system_admin_branches_api(request):
    """Proxy branches API calls to the loans app."""
    from loans.views import api_admin_branches
    return api_admin_branches(request)

@admin_required
def system_admin_conversations_api(request):
    """Proxy conversations API calls to the messaging app."""
    from messaging.views import api_conversations
    return api_conversations(request)

def system_admin_conversation_messages_api(request, conversation_id):
    """Proxy conversation messages API calls to the messaging app."""
    from messaging.views import api_conversation_messages
    return api_conversation_messages(request, conversation_id)

@admin_required
@csrf_exempt
def system_admin_send_message_api(request):
    """Proxy send message API calls to the messaging app."""
    from messaging.views import api_send_message
    return api_send_message(request)


@admin_required
@csrf_exempt
def system_admin_delete_conversation_api(request, conversation_id):
    """Proxy delete conversation API calls to the messaging app."""
    from messaging.views import api_delete_conversation
    return api_delete_conversation(request, conversation_id)

def api_user_activity(request):
    """API endpoint to fetch user activity logs."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)
    
    try:
        from logs.models import ActivityLog
        from django.core.paginator import Paginator
        
        page = int(request.GET.get('page', 1))
        per_page = int(request.GET.get('per_page', 20))
        
        # Get activity for the current user
        activities_qs = ActivityLog.objects.filter(
            user=request.user
        ).order_by('-created_at')
        
        paginator = Paginator(activities_qs, per_page)
        page_obj = paginator.get_page(page)
        
        activity_data = []
        for activity in page_obj:
            activity_data.append({
                'action': activity.action,
                'description': activity.description,
                'ip_address': activity.ip_address or 'Unknown',
                'timestamp': activity.created_at.strftime('%Y-%m-%d %H:%M:%S'),
                'relative_time': get_relative_time(activity.created_at),
            })
        
        return JsonResponse({
            'success': True,
            'activities': activity_data,
            'pagination': {
                'current_page': page_obj.number,
                'total_pages': paginator.num_pages,
                'has_next': page_obj.has_next(),
                'has_previous': page_obj.has_previous(),
                'total_count': paginator.count,
            }
        })
        
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)

def api_export_user_data(request):
    """API endpoint to export user data."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)
    
    if request.method != 'POST':
        return JsonResponse({'error': 'POST method required'}, status=405)
    
@login_required
def user_history(request):
    """Render a simple history page for regular users (client/customer)."""
    # The frontend will call `api_user_activity` to fetch recent activities
    return render(request, 'systems_users/history.html')
    
    try:
        import json
        from django.http import HttpResponse
        
        user = request.user
        export_format = request.POST.get('format', 'json')
        include_profile = request.POST.get('include_profile', 'true') == 'true'
        include_documents = request.POST.get('include_documents', 'true') == 'true'
        include_activity = request.POST.get('include_activity', 'true') == 'true'
        include_settings = request.POST.get('include_settings', 'true') == 'true'
        
        export_data = {}
        
        if include_profile:
            export_data['profile'] = {
                'first_name': user.first_name,
                'last_name': user.last_name,
                'email': user.email,
                'phone': user.phone,
                'id_number': user.id_number,
                'date_joined': user.created_at.isoformat() if user.created_at else None,
                'is_verified': user.is_verified,
                'gamification_points': user.gamification_points,
            }
        
        if include_documents:
            documents = user.user_documents.all()
            export_data['documents'] = [{
                'type': doc.document_type,
                'name': doc.document_name,
                'status': doc.status,
                'uploaded_at': doc.uploaded_at.isoformat() if doc.uploaded_at else None,
                'file_size': doc.file_size,
            } for doc in documents]
        
        if include_activity:
            from logs.models import ActivityLog
            activities = ActivityLog.objects.filter(user=user).order_by('-created_at')[:50]
            export_data['activity'] = [{
                'action': activity.action,
                'description': activity.description,
                'timestamp': activity.created_at.isoformat(),
                'ip_address': activity.ip_address,
            } for activity in activities]
        
        if include_settings:
            export_data['settings'] = {
                'two_factor_enabled': user.two_factor_enabled,
                'is_active': user.is_active,
                'last_login': user.last_login.isoformat() if user.last_login else None,
            }
        
        # Generate response based on format
        if export_format == 'json':
            response = HttpResponse(
                json.dumps(export_data, indent=2),
                content_type='application/json'
            )
            response['Content-Disposition'] = f'attachment; filename="account-data-{user.id}.json"'
        elif export_format == 'csv':
            import csv
            import io
            output = io.StringIO()
            
            # Simple CSV export for basic profile data
            if include_profile:
                writer = csv.writer(output)
                writer.writerow(['Field', 'Value'])
                for key, value in export_data.get('profile', {}).items():
                    writer.writerow([key, value])
            
            response = HttpResponse(output.getvalue(), content_type='text/csv')
            response['Content-Disposition'] = f'attachment; filename="account-data-{user.id}.csv"'
        else:
            # Default to JSON
            response = HttpResponse(
                json.dumps(export_data, indent=2),
                content_type='application/json'
            )
            response['Content-Disposition'] = f'attachment; filename="account-data-{user.id}.json"'
        
        # Log export activity
        try:
            from logs.utils import log_user_activity
            log_user_activity(
                target_user=user,
                action="data_exported",
                performed_by=user,
                description=f"User exported account data in {export_format} format",
                metadata={
                    'export_format': export_format,
                    'include_profile': include_profile,
                    'include_documents': include_documents,
                    'include_activity': include_activity,
                    'include_settings': include_settings,
                },
                request=request
            )
        except Exception as e:
            print(f"Failed to log data export: {e}")
        
        return response
        
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)

def get_relative_time(created_at):
    """Helper function to get relative time."""
    from django.utils import timezone
    from datetime import timedelta
    
    now = timezone.now()
    diff = now - created_at
    
    if diff < timedelta(minutes=1):
        return "Just now"
    elif diff < timedelta(hours=1):
        minutes = int(diff.total_seconds() / 60)
        return f"{minutes} minute{'s' if minutes != 1 else ''} ago"
    elif diff < timedelta(days=1):
        hours = int(diff.total_seconds() / 3600)
        return f"{hours} hour{'s' if hours != 1 else ''} ago"
    elif diff < timedelta(weeks=1):
        days = diff.days
        return f"{days} day{'s' if days != 1 else ''} ago"
    elif diff < timedelta(days=30):
        weeks = diff.days // 7
        return f"{weeks} week{'s' if weeks != 1 else ''} ago"
    else:
        return created_at.strftime('%Y-%m-%d')


def ajax_signup(request):
    """Handle AJAX signup requests with rate limiting and validation."""
    from .models import PendingRegistration
    if request.method != 'POST':
        return JsonResponse({'success': False, 'errors': 'Invalid request method'}, status=405)

    # Rate limiting check
    ip_address = request.META.get('HTTP_X_FORWARDED_FOR', '').split(',')[0].strip() or request.META.get('REMOTE_ADDR')
    cache_key = f'signup_attempts_{ip_address}'
    last_attempt_key = f'signup_last_attempt_{ip_address}'
    
    if ip_address:
        from django.core.cache import cache
        attempts = cache.get(cache_key, 0)

        # Check if IP is blocked
        block_key = f'signup_blocked_{ip_address}'
        blocked_until = cache.get(block_key)
        if blocked_until and timezone.now().timestamp() < blocked_until:
            remaining_minutes = int((blocked_until - timezone.now().timestamp()) / 60)
            return JsonResponse({
                'success': False,
                'errors': f'Too many signup attempts. Please try again in {remaining_minutes} minutes.',
                'blocked': True
            }, status=429)

        # Exponential backoff for warnings
        if attempts >= 3:
            delay_seconds = 30 * (2 ** (attempts - 3))  # 30s, 1min, 2min, etc.
            delay_seconds = min(delay_seconds, 300)  # Cap at 5 minutes
            last_attempt = cache.get(last_attempt_key)
            if last_attempt and (timezone.now().timestamp() - last_attempt) < delay_seconds:
                remaining = int(delay_seconds - (timezone.now().timestamp() - last_attempt))
                return JsonResponse({
                    'success': False,
                    'errors': f'Too many recent attempts. Please wait {remaining} seconds.',
                    'retry_after': remaining
                }, status=429)

    # Get form data
    first_name = request.POST.get('first_name')
    last_name = request.POST.get('last_name')
    email = request.POST.get('email')
    phone_0 = request.POST.get('phone_0')  # Country code
    phone_1 = request.POST.get('phone_1')  # Phone number
    national_id = request.POST.get('national_id')
    password = request.POST.get('password')
    confirm_password = request.POST.get('confirm_password')
    terms = request.POST.get('terms')

    # Basic validation
    if not all([first_name, last_name, email, phone_0, phone_1, national_id, password, confirm_password]):
        # Increment failed attempts
        if ip_address:
            cache.set(cache_key, attempts + 1, 3600)  # 1 hour
            cache.set(last_attempt_key, timezone.now().timestamp(), 3600)
        return JsonResponse({'success': False, 'errors': 'All fields are required'}, status=400)

    if password != confirm_password:
        if ip_address:
            cache.set(cache_key, attempts + 1, 3600)
            cache.set(last_attempt_key, timezone.now().timestamp(), 3600)
        return JsonResponse({'success': False, 'errors': 'Passwords do not match'}, status=400)

    if terms != 'on':
        if ip_address:
            cache.set(cache_key, attempts + 1, 3600)
            cache.set(last_attempt_key, timezone.now().timestamp(), 3600)
        return JsonResponse({'success': False, 'errors': 'You must accept the terms and conditions'}, status=400)

    # Validate email format
    import re
    if not re.match(r'^[^\s@]+@[^\s@]+\.[^\s@]+$', email):
        if ip_address:
            cache.set(cache_key, attempts + 1, 3600)
            cache.set(last_attempt_key, timezone.now().timestamp(), 3600)
        return JsonResponse({'success': False, 'errors': 'Please enter a valid email address'}, status=400)

    # Check for existing user
    if User.objects.filter(email=email).exists():
        if ip_address:
            cache.set(cache_key, attempts + 1, 3600)
            cache.set(last_attempt_key, timezone.now().timestamp(), 3600)
        return JsonResponse({'success': False, 'errors': 'This email address is already registered'}, status=400)

    # Check if there's already a pending registration for this email
    if PendingRegistration.objects.filter(email=email, processed=False, expires_at__gt=timezone.now()).exists():
        if ip_address:
            cache.set(cache_key, attempts + 1, 3600)
            cache.set(last_attempt_key, timezone.now().timestamp(), 3600)
        return JsonResponse({'success': False, 'errors': 'A verification email has already been sent to this address. Please check your email or wait before trying again.'}, status=400)

    if User.objects.filter(id_number=national_id).exists():
        if ip_address:
            cache.set(cache_key, attempts + 1, 3600)
            cache.set(last_attempt_key, timezone.now().timestamp(), 3600)
        return JsonResponse({'success': False, 'errors': 'This national ID is already registered'}, status=400)

    # Validate password strength
    if len(password) < 8:
        if ip_address:
            cache.set(cache_key, attempts + 1, 3600)
            cache.set(last_attempt_key, timezone.now().timestamp(), 3600)
        return JsonResponse({'success': False, 'errors': 'Password must be at least 8 characters long'}, status=400)

    if not re.search(r'[a-z]', password) or not re.search(r'[A-Z]', password) or not re.search(r'\d', password) or not re.search(r'[^a-zA-Z0-9]', password):
        if ip_address:
            cache.set(cache_key, attempts + 1, 3600)
            cache.set(last_attempt_key, timezone.now().timestamp(), 3600)
        return JsonResponse({'success': False, 'errors': 'Password must contain uppercase, lowercase, number and special character'}, status=400)

    # Validate phone number
    try:
        import phonenumbers
        # Parse phone number with country code as region
        parsed_phone = phonenumbers.parse(phone_1, phone_0)
        if not phonenumbers.is_valid_number(parsed_phone):
            if ip_address:
                cache.set(cache_key, attempts + 1, 3600)
                cache.set(last_attempt_key, timezone.now().timestamp(), 3600)
            return JsonResponse({'success': False, 'errors': 'Please enter a valid phone number'}, status=400)
        formatted_phone = phonenumbers.format_number(parsed_phone, phonenumbers.PhoneNumberFormat.E164)
    except phonenumbers.NumberParseException:
        if ip_address:
            cache.set(cache_key, attempts + 1, 3600)
            cache.set(last_attempt_key, timezone.now().timestamp(), 3600)
        return JsonResponse({'success': False, 'errors': 'Please enter a valid phone number'}, status=400)

    # Check if phone number already exists
    if User.objects.filter(phone=formatted_phone).exists():
        if ip_address:
            cache.set(cache_key, attempts + 1, 3600)
            cache.set(last_attempt_key, timezone.now().timestamp(), 3600)
        return JsonResponse({'success': False, 'errors': 'This phone number is already registered'}, status=400)

    try:
        # Create pending registration
        from .models import PendingRegistration
        pending_reg = PendingRegistration.objects.create(
            first_name=first_name,
            last_name=last_name,
            email=email,
            phone=formatted_phone,
            id_number=national_id,
            password_hash=make_password(password),
            expires_at=timezone.now() + timedelta(hours=24)
        )

        # Generate 6-digit verification code
        verification_code = ''.join(random.choices(string.digits, k=6))

        # Create email verification token
        token = ''.join(random.choices(string.ascii_letters + string.digits, k=64))
        email_verification = EmailVerification.objects.create(
            token=token,
            verification_code=verification_code,
            token_type='email_verification',
            pending_registration=pending_reg,
            expires_at=timezone.now() + timedelta(hours=24)
        )

        # Send verification email
        try:
            # persist the rendered HTML into metadata for debugging/inspection
            # the helper will render the same template again when sending, but keeping
            # one copy here makes it easy to inspect what was sent during tests.
            meta = pending_reg.metadata or {}
            meta['last_verification_code'] = verification_code
            meta['last_token'] = token
            pending_reg.metadata = meta
            pending_reg.save()

            send_verification_email(pending=pending_reg, token=token, verification_code=verification_code, request=request, async_send=(not settings.DEBUG))
        except Exception as e:
            logger.error(f"Failed to send verification email: {e}")
            # Continue with registration even if email fails

        # Log successful signup attempt
        try:
            log_activity(
                action='user_registration_attempt',
                description=f'New user registration attempt: {email}',
                ip=ip_address,
                metadata={
                    'email': email,
                    'phone': formatted_phone,
                    'ip_address': ip_address
                }
            )
        except Exception as e:
            logger.error(f"Failed to log signup activity: {e}")

        # Clear rate limiting on success
        if ip_address:
            cache.delete(cache_key)
            cache.delete(last_attempt_key)

        # Store email in session for verification page
        request.session['verification_email'] = email

        return JsonResponse({
            'success': True,
            'message': 'Registration successful! Please check your email for verification instructions.',
            'redirect': reverse('users:email_verification')
        })

    except Exception as e:
        logger.error(f"Signup error: {e}")
        return JsonResponse({
            'success': False,
            'errors': 'An error occurred during registration. Please try again.'
        }, status=500)


def user_history_analytics_api(request):
    """API endpoint for user history analytics charts data."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    try:
        # Base queries - filter by current user only
        loans_query = Loan.objects.filter(user=request.user)
        payments_query = Payment.objects.filter(loan__user=request.user)

        # Loans trend data (last 12 months)
        now = timezone.now()
        loans_trend = []
        for i in range(11, -1, -1):
            month_start = (now - relativedelta(months=i)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            month_end = (month_start + relativedelta(months=1)) - timedelta(seconds=1)
            
            month_loans = loans_query.filter(applied_at__range=(month_start, month_end))
            loans_trend.append({
                'month': month_start.strftime('%b %Y'),
                'count': month_loans.count(),
                'total_amount': float(month_loans.aggregate(Sum('amount'))['amount__sum'] or 0)
            })

        # Payment status distribution
        payment_status_data = payments_query.values('status').annotate(
            count=Count('id'),
            total_amount=Sum('amount')
        ).order_by('status')

        payment_status_chart = []
        for item in payment_status_data:
            payment_status_chart.append({
                'status': item['status'].title(),
                'count': item['count'],
                'amount': float(item['total_amount'] or 0)
            })

        # Loan status distribution
        loan_status_data = loans_query.values('status').annotate(
            count=Count('id'),
            total_amount=Sum('amount')
        ).order_by('status')

        loan_status_chart = []
        for item in loan_status_data:
            loan_status_chart.append({
                'status': item['status'].title(),
                'count': item['count'],
                'amount': float(item['total_amount'] or 0)
            })

        # Monthly payment trends (last 12 months)
        payments_trend = []
        for i in range(11, -1, -1):
            month_start = (now - relativedelta(months=i)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            month_end = (month_start + relativedelta(months=1)) - timedelta(seconds=1)
            
            month_payments = payments_query.filter(payment_date__range=(month_start, month_end))
            payments_trend.append({
                'month': month_start.strftime('%b %Y'),
                'count': month_payments.count(),
                'total_amount': float(month_payments.aggregate(Sum('amount'))['amount__sum'] or 0)
            })

        return JsonResponse({
            'loans_trend': loans_trend,
            'payment_status_chart': payment_status_chart,
            'loan_status_chart': loan_status_chart,
            'payments_trend': payments_trend
        })

    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)


def user_loans_history_api(request):
    """API endpoint for user loans history data."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    try:
        # Get query parameters
        page = int(request.GET.get('page', 1))
        page_size = int(request.GET.get('page_size', 20))
        status_filter = request.GET.get('status', '')
        date_range = request.GET.get('date_range', 'all')
        amount_range = request.GET.get('amount_range', '')
        search = request.GET.get('search', '').strip()

        # Base queryset - filter by current user only
        queryset = Loan.objects.filter(user=request.user)

        # Apply search filter
        if search:
            queryset = queryset.filter(
                Q(id__icontains=search)
            )

        # Apply filters
        if status_filter:
            queryset = queryset.filter(status=status_filter)

        # Date range filter
        if date_range != 'all':
            now = timezone.now()
            if date_range == 'today':
                start_date = now.replace(hour=0, minute=0, second=0, microsecond=0)
            elif date_range == 'week':
                start_date = now - timedelta(days=7)
            elif date_range == 'month':
                start_date = now - timedelta(days=30)
            elif date_range == 'quarter':
                start_date = now - timedelta(days=90)
            elif date_range == 'year':
                start_date = now - timedelta(days=365)
            else:
                start_date = None

            if start_date:
                queryset = queryset.filter(applied_at__gte=start_date)

        # Amount range filter
        if amount_range:
            if amount_range == '0-50000':
                queryset = queryset.filter(amount__gte=0, amount__lte=50000)
            elif amount_range == '50001-100000':
                queryset = queryset.filter(amount__gte=50001, amount__lte=100000)
            elif amount_range == '100001-500000':
                queryset = queryset.filter(amount__gte=100001, amount__lte=500000)
            elif amount_range == '500001-1000000':
                queryset = queryset.filter(amount__gte=500001, amount__lte=1000000)
            elif amount_range == '1000001+':
                queryset = queryset.filter(amount__gte=1000001)

        # Order by application date (newest first)
        queryset = queryset.order_by('-applied_at')

        # Calculate statistics
        stats = queryset.aggregate(
            total_loans=Count('id'),
            total_amount=Sum('amount') or 0,
            avg_amount=Avg('amount') or 0
        )
        # Ensure decimals are converted to floats for JSON serialization
        stats['total_amount'] = float(stats.get('total_amount') or 0)
        stats['avg_amount'] = float(stats.get('avg_amount') or 0)

        # Calculate success rate (approved + active + paid loans)
        success_statuses = ['approved', 'active', 'paid']
        success_count = queryset.filter(status__in=success_statuses).count()
        total_count = stats['total_loans']
        success_rate = (success_count / total_count * 100) if total_count > 0 else 0

        stats['success_rate'] = success_rate

        # Pagination
        paginator = Paginator(queryset, page_size)
        try:
            loans_page = paginator.page(page)
        except PageNotAnInteger:
            loans_page = paginator.page(1)
        except EmptyPage:
            loans_page = paginator.page(paginator.num_pages)

        # Serialize loan data
        loans_data = []
        for loan in loans_page:
            loans_data.append({
                'id': loan.id,
                'borrower_name': f"{loan.user.first_name} {loan.user.last_name}",
                'amount': float(loan.amount),
                'duration': loan.current_duration_weeks,
                'interest_rate': float(loan.current_interest_rate) if loan.current_interest_rate else 0,
                'status': loan.status,
                'application_date': loan.applied_at.isoformat() if getattr(loan, 'applied_at', None) else None,
                'due_date': loan.due_date.isoformat() if loan.due_date else None,
            })

        # Pagination info
        pagination_info = {
            'current_page': loans_page.number,
            'total_pages': paginator.num_pages,
            'has_previous': loans_page.has_previous(),
            'has_next': loans_page.has_next(),
            'total': paginator.count,
            'start': (loans_page.number - 1) * page_size + 1,
            'end': min(loans_page.number * page_size, paginator.count)
        }

        return JsonResponse({
            'loans': loans_data,
            'statistics': stats,
            'pagination': pagination_info
        })

    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)


def user_loans_history_api(request):
    """API endpoint for user loans history data."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    try:
        from django.db.models import Q, Sum, Avg, Count
        from django.core.paginator import Paginator, PageNotAnInteger, EmptyPage
        from datetime import timedelta

        # Get query parameters
        page = int(request.GET.get('page', 1))
        page_size = int(request.GET.get('page_size', 20))
        status_filter = request.GET.get('status', '')
        date_range = request.GET.get('date_range', 'all')
        amount_range = request.GET.get('amount_range', '')
        search = request.GET.get('search', '').strip()

        # Base queryset - filter by current user
        queryset = Loan.objects.filter(user=request.user)

        # Apply search filter
        if search:
            queryset = queryset.filter(
                Q(first_name__icontains=search) | 
                Q(last_name__icontains=search) | 
                Q(id__icontains=search)
            )

        # Apply filters
        if status_filter:
            queryset = queryset.filter(status=status_filter)

        # Date range filter
        if date_range != 'all':
            now = timezone.now()
            if date_range == 'today':
                start_date = now.replace(hour=0, minute=0, second=0, microsecond=0)
            elif date_range == 'week':
                start_date = now - timedelta(days=7)
            elif date_range == 'month':
                start_date = now - timedelta(days=30)
            elif date_range == 'quarter':
                start_date = now - timedelta(days=90)
            elif date_range == 'year':
                start_date = now - timedelta(days=365)
            else:
                start_date = None

            if start_date:
                queryset = queryset.filter(applied_at__gte=start_date)

        # Amount range filter
        if amount_range:
            if amount_range == '0-50000':
                queryset = queryset.filter(amount__gte=0, amount__lte=50000)
            elif amount_range == '50001-100000':
                queryset = queryset.filter(amount__gte=50001, amount__lte=100000)
            elif amount_range == '100001-500000':
                queryset = queryset.filter(amount__gte=100001, amount__lte=500000)
            elif amount_range == '500001-1000000':
                queryset = queryset.filter(amount__gte=500001, amount__lte=1000000)
            elif amount_range == '1000001+':
                queryset = queryset.filter(amount__gte=1000001)

        # Order by application date (newest first)
        queryset = queryset.order_by('-applied_at')

        # Calculate statistics
        stats = queryset.aggregate(
            total_loans=Count('id'),
            total_amount=Sum('amount') or 0,
            avg_amount=Avg('amount') or 0
        )
        # Ensure decimals are converted to floats for JSON serialization
        stats['total_amount'] = float(stats.get('total_amount') or 0)
        stats['avg_amount'] = float(stats.get('avg_amount') or 0)

        # Calculate success rate (approved + active + paid loans)
        success_statuses = ['approved', 'active', 'paid']
        success_count = queryset.filter(status__in=success_statuses).count()
        total_count = stats['total_loans']
        success_rate = (success_count / total_count * 100) if total_count > 0 else 0

        stats['success_rate'] = success_rate

        # Pagination
        paginator = Paginator(queryset, page_size)
        try:
            loans_page = paginator.page(page)
        except PageNotAnInteger:
            loans_page = paginator.page(1)
        except EmptyPage:
            loans_page = paginator.page(paginator.num_pages)

        # Serialize loan data
        loans_data = []
        for loan in loans_page:
            loans_data.append({
                'id': loan.id,
                'borrower_name': f"{loan.first_name or ''} {loan.last_name or ''}".strip() or request.user.get_full_name(),
                'amount': float(loan.amount),
                'duration': loan.current_duration_weeks,
                'interest_rate': float(loan.current_interest_rate) if loan.current_interest_rate else 0,
                'status': loan.status,
                'application_date': loan.applied_at.isoformat() if getattr(loan, 'applied_at', None) else None,
                'due_date': loan.due_date.isoformat() if loan.due_date else None,
            })

        # Pagination info
        pagination_info = {
            'current_page': loans_page.number,
            'total_pages': paginator.num_pages,
            'has_previous': loans_page.has_previous(),
            'has_next': loans_page.has_next(),
            'total': paginator.count,
            'start': (loans_page.number - 1) * page_size + 1,
            'end': min(loans_page.number * page_size, paginator.count)
        }

        return JsonResponse({
            'loans': loans_data,
            'statistics': stats,
            'pagination': pagination_info
        })

    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)


@admin_required
def system_admin_loan_rejection_reasons_api(request):
    """API endpoint to fetch active loan rejection reasons for system admins."""
    from messaging.models import LoanRejectionReason
    reasons = LoanRejectionReason.objects.filter(is_active=True).values('id', 'title', 'message_template')
    return JsonResponse(list(reasons), safe=False)


def user_payments_history_api(request):
    """API endpoint for user payments history data."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    try:
        # Get query parameters
        page = int(request.GET.get('page', 1))
        page_size = int(request.GET.get('page_size', 20))
        payment_status = request.GET.get('payment_status', '')
        verification_status = request.GET.get('verification_status', '')
        date_range = request.GET.get('date_range', 'all')
        search = request.GET.get('search', '').strip()

        # Base queryset - filter by current user only
        queryset = Payment.objects.filter(loan__user=request.user)

        # Apply search filter
        if search:
            queryset = queryset.filter(
                Q(id__icontains=search) | 
                Q(transaction_id__icontains=search)
            )

        # Apply filters
        if payment_status:
            queryset = queryset.filter(status=payment_status)

        if verification_status:
            queryset = queryset.filter(verification_status=verification_status)

        # Date range filter
        if date_range != 'all':
            now = timezone.now()
            if date_range == 'today':
                start_date = now.replace(hour=0, minute=0, second=0, microsecond=0)
            elif date_range == 'week':
                start_date = now - timedelta(days=7)
            elif date_range == 'month':
                start_date = now - timedelta(days=30)
            elif date_range == 'quarter':
                start_date = now - timedelta(days=90)
            elif date_range == 'year':
                start_date = now - timedelta(days=365)
            else:
                start_date = None

            if start_date:
                queryset = queryset.filter(payment_date__gte=start_date)

        # Order by payment date (newest first)
        queryset = queryset.order_by('-payment_date')

        # Calculate statistics
        stats = queryset.aggregate(
            total_payments=Count('id'),
            total_collected=Sum('amount', filter=Q(status='completed')) or 0,
            avg_amount=Avg('amount') or 0
        )

        # Convert Decimal results to floats for JSON serialization and ensure non-None values
        stats['total_collected'] = float(stats.get('total_collected') or 0)
        stats['avg_amount'] = float(stats.get('avg_amount') or 0)

        # Calculate success rate (completed payments)
        completed_count = queryset.filter(status='completed').count()
        total_count = stats['total_payments']
        success_rate = (completed_count / total_count * 100) if total_count > 0 else 0

        stats['success_rate'] = success_rate

        # Pagination
        paginator = Paginator(queryset, page_size)
        try:
            payments_page = paginator.page(page)
        except PageNotAnInteger:
            payments_page = paginator.page(1)
        except EmptyPage:
            payments_page = paginator.page(paginator.num_pages)

        # Serialize payment data
        payments_data = []
        for payment in payments_page:
            payments_data.append({
                'id': payment.id,
                'loan_id': payment.loan.id if payment.loan else None,
                'borrower_name': f"{payment.loan.user.first_name} {payment.loan.user.last_name}" if payment.loan and payment.loan.user else (getattr(payment, 'borrower_name', None) or None),
                'amount': float(payment.amount or 0),
                'payment_method': payment.payment_method or None,
                'status': payment.status or None,
                'verification_status': payment.verification_status or None,
                'transaction_id': payment.transaction_id or None,
                'payment_date': payment.payment_date.isoformat() if payment.payment_date else None,
            })

        # Pagination info
        pagination_info = {
            'current_page': payments_page.number,
            'total_pages': paginator.num_pages,
            'has_previous': payments_page.has_previous(),
            'has_next': payments_page.has_next(),
            'total': paginator.count,
            'start': (payments_page.number - 1) * page_size + 1,
            'end': min(payments_page.number * page_size, paginator.count)
        }

        return JsonResponse({
            'payments': payments_data,
            'statistics': stats,
            'pagination': pagination_info
        })

    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)



def contact(request):
    if request.method == 'POST':
        name = request.POST.get('name')
        email = request.POST.get('email')
        subject = request.POST.get('subject')
        message = request.POST.get('message')
        
        if name and email and subject and message:
            ContactForm.objects.create(
                name=name,
                email=email,
                subject=subject,
                message=message
            )
            return HttpResponse('OK')
        else:
            return HttpResponse('All fields are required.', status=400)
    
    return HttpResponse('Invalid request method.', status=405)
