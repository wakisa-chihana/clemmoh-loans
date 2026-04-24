from django.template.loader import render_to_string
from django.core.mail import get_connection, EmailMultiAlternatives
from django.conf import settings
from django.utils import timezone
from django.utils.html import strip_tags
import threading
import io
import traceback
from pathlib import Path
from .models import AdminProfile


def _write_smtp_debug(smtp_log, success=True, exception_info=None):
    """Write SMTP debug output to log file for troubleshooting."""
    try:
        base = getattr(settings, 'BASE_DIR', Path('.'))
        path = Path(base) / 'smtp_debug.log'
        with open(path, 'a', encoding='utf-8') as f:
            f.write('\n' + '='*80 + '\n')
            f.write(f'--- SMTP {"Success" if success else "FAILURE"} @ {timezone.now()} ---\n')
            f.write('='*80 + '\n')
            if exception_info:
                f.write('EXCEPTION:\n')
                f.write(exception_info)
                f.write('\n' + '-'*80 + '\n')
            f.write('SMTP DEBUG OUTPUT:\n')
            f.write(smtp_log.getvalue())
            f.write('\n')
    except Exception as log_error:
        # Best-effort only; do not raise from logging failures
        print(f"Warning: Could not write to smtp_debug.log: {log_error}")


def _send_email(subject, html_content, to_email, from_email=None):
    """Internal function to send email with detailed error logging."""
    smtp_log = io.StringIO()
    conn = None
    try:
        # Create connection with debug output
        conn = get_connection(
            debug_level=1 if settings.DEBUG else 0,
            stream=smtp_log
        )
        
        # Open connection explicitly to catch connection errors
        conn.open()
        
        # Prepare email
        text_content = strip_tags(html_content)
        from_addr = from_email or settings.DEFAULT_FROM_EMAIL
        
        msg = EmailMultiAlternatives(
            subject=subject,
            body=text_content,
            from_email=from_addr,
            to=[to_email],
            connection=conn
        )
        msg.attach_alternative(html_content, "text/html")
        
        # Send email
        msg.send(fail_silently=False)
        
        # Log success
        _write_smtp_debug(smtp_log, success=True)
        
        if settings.DEBUG:
            print(f"✓ Email sent successfully to {to_email}")
        
    except Exception as e:
        # Capture full traceback
        exception_info = traceback.format_exc()
        
        # Log the failure with exception details
        _write_smtp_debug(smtp_log, success=False, exception_info=exception_info)
        
        # Print to console in DEBUG mode
        if settings.DEBUG:
            print(f"\n{'='*80}")
            print(f"✗ EMAIL SEND FAILED")
            print(f"{'='*80}")
            print(f"To: {to_email}")
            print(f"Subject: {subject}")
            print(f"From: {from_email or settings.DEFAULT_FROM_EMAIL}")
            print(f"\nError: {str(e)}")
            print(f"\nFull traceback:")
            print(exception_info)
            print(f"{'='*80}\n")
        
        # Re-raise the exception so caller can handle it
        raise
    
    finally:
        # Always close connection
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def send_verification_email(pending, token, verification_code, request=None, async_send=True):
    """
    Render and send the verification email for a PendingRegistration.

    Args:
        pending: PendingRegistration instance
        token: Verification token string
        verification_code: 6-digit verification code
        request: Django request object (optional, for building absolute URLs)
        async_send: If True, send in background thread; if False, send synchronously

    Returns:
        True if email was queued/sent successfully

    Raises:
        Exception: If async_send=False and email sending fails
        
    Note:
        - When async_send=True, exceptions in the background thread won't be caught
        - When async_send=False (DEBUG mode), exceptions will propagate to caller
    """
    # Build verification link if request is available
    verification_link = None
    if request is not None:
        try:
            from django.urls import reverse
            verification_link = request.build_absolute_uri(
                reverse('users:verify_email', args=[token])
            )
        except Exception as e:
            if settings.DEBUG:
                print(f"Warning: Could not build verification link: {e}")
            verification_link = None

    # Render email template
    try:
        html_content = render_to_string('emails/verification_email.html', {
            'first_name': pending.first_name,
            'verification_code': verification_code,
            'verification_link': verification_link or '',
            'current_year': timezone.now().year
        })
    except Exception as e:
        if settings.DEBUG:
            print(f"Error rendering email template: {e}")
        raise

    subject = 'Verify Your Email Address - Clemmoh Loans'
    to_email = pending.email
    from_email = settings.DEFAULT_FROM_EMAIL

    if settings.DEBUG:
        print(f"\n{'='*80}")
        print(f"PREPARING TO SEND VERIFICATION EMAIL")
        print(f"{'='*80}")
        print(f"To: {to_email}")
        print(f"From: {from_email}")
        print(f"Subject: {subject}")
        print(f"Verification Code: {verification_code}")
        print(f"Verification Link: {verification_link or 'N/A'}")
        print(f"Async Send: {async_send}")
        print(f"{'='*80}\n")

    if async_send:
        # Send in background thread
        # Note: Exceptions in this thread won't be caught by the caller
        def send_async():
            try:
                _send_email(subject, html_content, to_email, from_email)
            except Exception as e:
                # Log async failures
                if settings.DEBUG:
                    print(f"Async email send failed: {e}")
        
        thread = threading.Thread(target=send_async, daemon=True)
        thread.start()
        return True
    else:
        # Send synchronously - exceptions will propagate to caller
        _send_email(subject, html_content, to_email, from_email)
        return True


def send_two_factor_email(user, verification_code, request=None, async_send=True):
    """
    Render and send the two-factor authentication email.

    Args:
        user: User instance requiring 2FA
        verification_code: 6-digit verification code
        request: Django request object (optional)
        async_send: If True, send in background thread; if False, send synchronously

    Returns:
        True if email was queued/sent successfully

    Raises:
        Exception: If async_send=False and email sending fails
    """
    # Render email template
    try:
        html_content = render_to_string('emails/two_factor_email.html', {
            'first_name': user.first_name,
            'verification_code': verification_code,
            'current_year': timezone.now().year
        })
    except Exception as e:
        if settings.DEBUG:
            print(f"Error rendering 2FA email template: {e}")
        raise

    subject = 'Your Two-Factor Authentication Code - Clemmoh Loans'
    to_email = user.email
    from_email = settings.DEFAULT_FROM_EMAIL

    if settings.DEBUG:
        print(f"\n{'='*80}")
        print(f"PREPARING TO SEND 2FA EMAIL")
        print(f"{'='*80}")
        print(f"To: {to_email}")
        print(f"From: {from_email}")
        print(f"Subject: {subject}")
        print(f"Verification Code: {verification_code}")
        print(f"Async Send: {async_send}")
        print(f"{'='*80}\n")

    if async_send:
        # Send in background thread
        def send_async():
            try:
                _send_email(subject, html_content, to_email, from_email)
            except Exception as e:
                if settings.DEBUG:
                    print(f"Async 2FA email send failed: {e}")
        
        thread = threading.Thread(target=send_async, daemon=True)
        thread.start()
        return True
    else:
        # Send synchronously - exceptions will propagate to caller
        _send_email(subject, html_content, to_email, from_email)
        return True


def send_email_change_verification_email(user, new_email, token, verification_code, request=None, async_send=True):
    """
    Render and send the email change verification email.

    Args:
        user: User instance requesting email change
        new_email: The new email address to verify
        token: Verification token string
        verification_code: 6-digit verification code
        request: Django request object (optional, for building absolute URLs)
        async_send: If True, send in background thread; if False, send synchronously

    Returns:
        True if email was queued/sent successfully

    Raises:
        Exception: If async_send=False and email sending fails
    """
    # Build verification link if request is available
    verification_link = None
    if request is not None:
        try:
            from django.urls import reverse
            verification_link = request.build_absolute_uri(
                reverse('users:verify_email_change', args=[token])
            )
        except Exception as e:
            if settings.DEBUG:
                print(f"Warning: Could not build verification link: {e}")
            verification_link = None

    # Render email template
    try:
        html_content = render_to_string('emails/email_change_verification.html', {
            'first_name': user.first_name,
            'verification_code': verification_code,
            'verification_link': verification_link or '',
            'current_year': timezone.now().year
        })
    except Exception as e:
        if settings.DEBUG:
            print(f"Error rendering email change template: {e}")
        raise

    subject = 'Verify Your New Email Address - Clemmoh Loans'
    to_email = new_email
    from_email = settings.DEFAULT_FROM_EMAIL

    if settings.DEBUG:
        print(f"\n{'='*80}")
        print(f"PREPARING TO SEND EMAIL CHANGE VERIFICATION EMAIL")
        print(f"{'='*80}")
        print(f"To: {to_email}")
        print(f"From: {from_email}")
        print(f"Subject: {subject}")
        print(f"Verification Code: {verification_code}")
        print(f"Verification Link: {verification_link or 'N/A'}")
        print(f"Async Send: {async_send}")
        print(f"{'='*80}\n")

    if async_send:
        # Send in background thread
        def send_async():
            try:
                _send_email(subject, html_content, to_email, from_email)
            except Exception as e:
                # Log async failures
                if settings.DEBUG:
                    print(f"Async email change verification send failed: {e}")
        
        thread = threading.Thread(target=send_async, daemon=True)
        thread.start()
        return True
    else:
        # Send synchronously - exceptions will propagate to caller
        _send_email(subject, html_content, to_email, from_email)
        return True


def send_password_reset_email(user, token, request=None, async_send=True):
    """
    Render and send the password reset email.

    Args:
        user: User instance requesting password reset
        token: Reset token string
        reset_code: 6-digit reset code
        request: Django request object (optional, for building absolute URLs)
        async_send: If True, send in background thread; if False, send synchronously

    Returns:
        True if email was queued/sent successfully

    Raises:
        Exception: If async_send=False and email sending fails
    """
    # Build password reset link if request is available
    reset_link = None
    if request is not None:
        try:
            from django.urls import reverse
            reset_link = request.build_absolute_uri(
                reverse('users:reset_password', args=[token])
            )
        except Exception as e:
            if settings.DEBUG:
                print(f"Warning: Could not build reset link: {e}")
            reset_link = None

    # Render email template
    try:
        html_content = render_to_string('emails/password_reset_email.html', {
            'first_name': user.first_name,
            'reset_link': reset_link or '',
            'current_year': timezone.now().year
        })
    except Exception as e:
        if settings.DEBUG:
            print(f"Error rendering password reset email template: {e}")
        raise

    subject = 'Password Reset Request - Clemmoh Loans'
    to_email = user.email
    from_email = settings.DEFAULT_FROM_EMAIL

    if settings.DEBUG:
        print(f"\n{'='*80}")
        print(f"PREPARING TO SEND PASSWORD RESET EMAIL")
        print(f"{'='*80}")
        print(f"To: {to_email}")
        print(f"From: {from_email}")
        print(f"Subject: {subject}")
        print(f"Reset Link: {reset_link or 'N/A'}")
        print(f"Async Send: {async_send}")
        print(f"{'='*80}\n")

    if async_send:
        # Send in background thread
        def send_async():
            try:
                _send_email(subject, html_content, to_email, from_email)
            except Exception as e:
                # Log async failures
                if settings.DEBUG:
                    print(f"Async password reset email send failed: {e}")
        
        thread = threading.Thread(target=send_async, daemon=True)
        thread.start()
        return True
    else:
        # Send synchronously - exceptions will propagate to caller
        _send_email(subject, html_content, to_email, from_email)
        return True


def send_security_notification_email(user, notification_type, action, request=None, async_send=True):
    """
    Render and send security notification emails (2FA toggle, password change, etc.).

    Args:
        user: User instance
        notification_type: Type of security notification (2fa_toggle, password_change, etc.)
        action: Action performed (enabled, disabled, changed, etc.)
        request: Django request object (optional)
        async_send: If True, send in background thread; if False, send synchronously

    Returns:
        True if email was queued/sent successfully

    Raises:
        Exception: If async_send=False and email sending fails
    """
    # Get user's IP address from request
    ip_address = 'Unknown'
    if request:
        ip_address = request.META.get('HTTP_X_FORWARDED_FOR', '').split(',')[0].strip()
        if not ip_address:
            ip_address = request.META.get('REMOTE_ADDR', 'Unknown')

    # Prepare template context
    context = {
        'first_name': user.first_name,
        'action': action,
        'notification_type': notification_type,
        'ip_address': ip_address,
        'timestamp': timezone.now(),
        'current_year': timezone.now().year
    }

    # Determine subject and template based on notification type
    if notification_type == '2fa_toggle':
        subject = f'Two-Factor Authentication {action.title()} - Clemmoh Loans'
        template = 'emails/security_notification_email.html'
        context.update({
            'action_description': f"Two-factor authentication has been {action} for your account",
            'security_tip': "If you didn't make this change, please contact our support team immediately."
        })
    elif notification_type == 'password_change':
        subject = 'Password Changed Successfully - Clemmoh Loans'
        template = 'emails/security_notification_email.html'
        context.update({
            'action_description': "Your account password has been changed successfully",
            'security_tip': "If you didn't make this change, please contact our support team immediately and consider changing your password."
        })
    else:
        subject = 'Security Alert - Clemmoh Loans'
        template = 'emails/security_notification_email.html'
        context.update({
            'action_description': f"A security action has been performed on your account: {action}",
            'security_tip': "If you didn't make this change, please contact our support team immediately."
        })

    # Render email template
    try:
        html_content = render_to_string(template, context)
    except Exception as e:
        if settings.DEBUG:
            print(f"Error rendering security notification email template: {e}")
        raise

    to_email = user.email
    from_email = settings.DEFAULT_FROM_EMAIL

    if settings.DEBUG:
        print(f"\n{'='*80}")
        print(f"PREPARING TO SEND SECURITY NOTIFICATION EMAIL")
        print(f"{'='*80}")
        print(f"To: {to_email}")
        print(f"From: {from_email}")
        print(f"Subject: {subject}")
        print(f"Notification Type: {notification_type}")
        print(f"Action: {action}")
        print(f"IP Address: {ip_address}")
        print(f"Async Send: {async_send}")
        print(f"{'='*80}\n")

    if async_send:
        # Send in background thread
        def send_async():
            try:
                _send_email(subject, html_content, to_email, from_email)
            except Exception as e:
                if settings.DEBUG:
                    print(f"Async security notification email send failed: {e}")
        
        thread = threading.Thread(target=send_async, daemon=True)
        thread.start()
        return True
    else:
        # Send synchronously - exceptions will propagate to caller
        _send_email(subject, html_content, to_email, from_email)
        return True


def send_document_notification_email(user, document, notification_type, request=None, async_send=True):
    """
    Render and send document-related notification emails.

    Args:
        user: User instance
        document: Document instance
        notification_type: Type of document notification (document_uploaded, document_approved, etc.)
        request: Django request object (optional)
        async_send: If True, send in background thread; if False, send synchronously

    Returns:
        True if email was queued/sent successfully

    Raises:
        Exception: If async_send=False and email sending fails
    """
    # Prepare template context
    context = {
        'first_name': user.first_name,
        'document': document,
        'document_type': document.get_document_type_display() if hasattr(document, 'get_document_type_display') else document.document_type,
        'document_name': document.document_name,
        'notification_type': notification_type,
        'timestamp': timezone.now(),
        'current_year': timezone.now().year
    }

    # Determine subject and template based on notification type
    if notification_type == 'document_uploaded':
        subject = 'Document Uploaded Successfully - Clemmoh Loans'
        template = 'emails/document_notification_email.html'
        context.update({
            'action_description': f"Your {context['document_type']} document '{document.document_name}' has been uploaded successfully",
            'next_steps': "Your document is now pending review by our team. You will receive another email once the review is complete.",
            'status': 'uploaded'
        })
    elif notification_type == 'document_approved':
        subject = 'Document Approved - Clemmoh Loans'
        template = 'emails/document_notification_email.html'
        context.update({
            'action_description': f"Your {context['document_type']} document '{document.document_name}' has been approved",
            'next_steps': "You can now proceed with your loan application or other services.",
            'status': 'approved'
        })
    elif notification_type == 'document_rejected':
        subject = 'Document Requires Attention - Clemmoh Loans'
        template = 'emails/document_notification_email.html'
        context.update({
            'action_description': f"Your {context['document_type']} document '{document.document_name}' requires attention",
            'next_steps': "Please check your account for more details and upload a corrected version if needed.",
            'status': 'rejected'
        })
    else:
        subject = 'Document Update - Clemmoh Loans'
        template = 'emails/document_notification_email.html'
        context.update({
            'action_description': f"There has been an update to your {context['document_type']} document '{document.document_name}'",
            'next_steps': "Please check your account for more details.",
            'status': 'updated'
        })

    # Render email template
    try:
        html_content = render_to_string(template, context)
    except Exception as e:
        if settings.DEBUG:
            print(f"Error rendering document notification email template: {e}")
        raise

    to_email = user.email
    from_email = settings.DEFAULT_FROM_EMAIL

    if settings.DEBUG:
        print(f"\n{'='*80}")
        print(f"PREPARING TO SEND DOCUMENT NOTIFICATION EMAIL")
        print(f"{'='*80}")
        print(f"To: {to_email}")
        print(f"From: {from_email}")
        print(f"Subject: {subject}")
        print(f"Notification Type: {notification_type}")
        print(f"Document: {document.document_name}")
        print(f"Document Type: {context['document_type']}")
        print(f"Async Send: {async_send}")
        print(f"{'='*80}\n")

    if async_send:
        # Send in background thread
        def send_async():
            try:
                _send_email(subject, html_content, to_email, from_email)
            except Exception as e:
                if settings.DEBUG:
                    print(f"Async document notification email send failed: {e}")
        
        thread = threading.Thread(target=send_async, daemon=True)
        thread.start()
        return True
    else:
        # Send synchronously - exceptions will propagate to caller
        _send_email(subject, html_content, to_email, from_email)
        return True


def send_loan_application_confirmation_email(loan, request=None, async_send=True):
    """
    Send loan application confirmation email to the applicant.

    Args:
        loan: Loan instance
        request: Django request object (optional)
        async_send: If True, send in background thread; if False, send synchronously

    Returns:
        True if email was queued/sent successfully

    Raises:
        Exception: If async_send=False and email sending fails
    """
    try:
        html_content = render_to_string('emails/loan_application_confirmation.html', {
            'first_name': loan.first_name,
            'last_name': loan.last_name,
            'email': loan.email,
            'phone': getattr(loan, 'phone', None),
            'branch_name': loan.branch.branch_name if loan.branch else 'N/A',
            'application_id': loan.application_id,
            'amount': float(loan.amount),
            'duration_weeks': loan.original_duration_weeks,
            'weekly_payment': float(loan.weekly_payment),
            'total_amount': float(loan.total_amount_to_repay),
            'current_year': timezone.now().year
        })
    except Exception as e:
        if settings.DEBUG:
            print(f"Error rendering loan application confirmation email template: {e}")
        raise

    subject = f'Loan Application Received - {loan.application_id}'
    to_email = loan.email
    from_email = settings.DEFAULT_FROM_EMAIL
    to_email = loan.email
    from_email = settings.DEFAULT_FROM_EMAIL

    if async_send:
        def send_async():
            try:
                _send_email(subject, html_content, to_email, from_email)
            except Exception as e:
                if settings.DEBUG:
                    print(f"Async loan application confirmation email send failed: {e}")

        thread = threading.Thread(target=send_async, daemon=True)
        thread.start()
        return True
    else:
        # Send synchronously - exceptions will propagate to caller
        _send_email(subject, html_content, to_email, from_email)
        return True


def send_loan_application_admin_notification_email(loan, admin_user, request=None, async_send=True):
    """
    Send loan application notification email to branch administrators.

    Args:
        loan: Loan instance
        admin_user: User instance of the administrator
        request: Django request object (optional)
        async_send: If True, send in background thread; if False, send synchronously

    Returns:
        True if email was queued/sent successfully

    Raises:
        Exception: If async_send=False and email sending fails
    """
    # Build admin URL if request is available
    admin_url = None
    if request is not None:
        try:
            from django.urls import reverse
            admin_url = request.build_absolute_uri(
                reverse('admin:loans_loan_change', args=[loan.pk])
            )
        except Exception as e:
            if settings.DEBUG:
                print(f"Warning: Could not build admin URL: {e}")
            admin_url = None

    try:
        html_content = render_to_string('emails/loan_application_admin_notification.html', {
            'first_name': loan.first_name,
            'last_name': loan.last_name,
            'email': loan.email,
            'phone': getattr(loan, 'phone', None),
            'id_number': getattr(loan, 'id_number', None),
            'branch_name': loan.branch.branch_name if loan.branch else 'N/A',
            'application_id': loan.application_id,
            'amount': float(loan.amount),
            'duration_weeks': loan.original_duration_weeks,
            'weekly_payment': float(loan.weekly_payment),
            'total_amount': float(loan.total_amount_to_repay),
            'monthly_income': float(getattr(loan, 'monthly_income', 0)),
            'loan_purpose': getattr(loan, 'loan_purpose', 'Not specified'),
            'submitted_at': loan.applied_at or loan.created_at,
            'admin_url': admin_url or '#',
            'current_year': timezone.now().year
        })
    except Exception as e:
        if settings.DEBUG:
            print(f"Error rendering loan application admin notification email template: {e}")
        raise

    subject = f'New Loan Application - {loan.application_id} - {loan.branch.branch_name if loan.branch else "Unassigned"}'
    to_email = admin_user.email
    from_email = settings.DEFAULT_FROM_EMAIL
    to_email = admin_user.email
    from_email = settings.DEFAULT_FROM_EMAIL

    if async_send:
        def send_async():
            try:
                _send_email(subject, html_content, to_email, from_email)
            except Exception as e:
                if settings.DEBUG:
                    print(f"Async loan application admin notification email send failed: {e}")

        thread = threading.Thread(target=send_async, daemon=True)
        thread.start()
        return True
    else:
        # Send synchronously - exceptions will propagate to caller
        _send_email(subject, html_content, to_email, from_email)
        return True


def send_loan_approval_email(loan, request=None, async_send=True):
    """
    Send loan approval notification email to the applicant.

    Args:
        loan: Loan instance
        request: Django request object (optional)
        async_send: If True, send in background thread; if False, send synchronously

    Returns:
        True if email was queued/sent successfully

    Raises:
        Exception: If async_send=False and email sending fails
    """
    # Build loan details URL if request is available
    loan_details_url = None
    if request is not None:
        try:
            from django.urls import reverse
            loan_details_url = request.build_absolute_uri(
                reverse('loan_details', args=[loan.application_id])
            )
        except Exception as e:
            if settings.DEBUG:
                print(f"Warning: Could not build loan details URL: {e}")
            loan_details_url = None

    try:
        html_content = render_to_string('emails/loan_approval_notification.html', {
            'first_name': loan.first_name,
            'last_name': loan.last_name,
            'email': loan.email,
            'phone': getattr(loan, 'phone', None),
            'branch_name': loan.branch.branch_name if loan.branch else 'N/A',
            'application_id': loan.application_id,
            'amount': float(loan.amount),
            'duration_weeks': loan.original_duration_weeks,
            'weekly_payment': float(loan.weekly_payment),
            'total_amount': float(loan.total_amount_to_repay),
            'approved_at': loan.approved_at or timezone.now(),
            'due_date': loan.due_date,
            'loan_details_url': loan_details_url or '#',
            'current_year': timezone.now().year
        })
    except Exception as e:
        if settings.DEBUG:
            print(f"Error rendering loan approval email template: {e}")
        raise

    subject = f'Congratulations! Your Loan Application Has Been Approved - {loan.application_id}'
    to_email = loan.email
    from_email = settings.DEFAULT_FROM_EMAIL

    if async_send:
        def send_async():
            try:
                _send_email(subject, html_content, to_email, from_email)
            except Exception as e:
                if settings.DEBUG:
                    print(f"Async loan approval email send failed: {e}")

        thread = threading.Thread(target=send_async, daemon=True)
        thread.start()
        return True
    else:
        # Send synchronously - exceptions will propagate to caller
        _send_email(subject, html_content, to_email, from_email)
        return True


def send_loan_rejection_email(loan, rejection_reason=None, request=None, async_send=True):
    """
    Send loan rejection notification email to the applicant.

    Args:
        loan: Loan instance
        rejection_reason: Rejection reason text (optional)
        request: Django request object (optional)
        async_send: If True, send in background thread; if False, send synchronously

    Returns:
        True if email was queued/sent successfully

    Raises:
        Exception: If async_send=False and email sending fails
    """
    # Build apply again URL if request is available
    apply_again_url = None
    if request is not None:
        try:
            from django.urls import reverse
            apply_again_url = request.build_absolute_uri(reverse('apply_loan'))
        except Exception as e:
            if settings.DEBUG:
                print(f"Warning: Could not build apply again URL: {e}")
            apply_again_url = None

    try:
        html_content = render_to_string('emails/loan_rejection_notification.html', {
            'first_name': loan.first_name,
            'last_name': loan.last_name,
            'email': loan.email,
            'phone': getattr(loan, 'phone', None),
            'branch_name': loan.branch.branch_name if loan.branch else 'N/A',
            'application_id': loan.application_id,
            'amount': float(loan.amount),
            'duration_weeks': loan.original_duration_weeks,
            'rejected_at': loan.rejected_at or timezone.now(),
            'due_date': loan.due_date,
            'rejection_reason': rejection_reason,
            'apply_again_url': apply_again_url or '#',
            'current_year': timezone.now().year
        })
    except Exception as e:
        if settings.DEBUG:
            print(f"Error rendering loan rejection email template: {e}")
        raise

    subject = f'Loan Application Status Update - {loan.application_id}'
    to_email = loan.email
    from_email = settings.DEFAULT_FROM_EMAIL

    if async_send:
        def send_async():
            try:
                _send_email(subject, html_content, to_email, from_email)
            except Exception as e:
                if settings.DEBUG:
                    print(f"Async loan rejection email send failed: {e}")

        thread = threading.Thread(target=send_async, daemon=True)
        thread.start()
        return True
    else:
        # Send synchronously - exceptions will propagate to caller
        _send_email(subject, html_content, to_email, from_email)
        return True


def send_admin_assignment_email(admin_profile, assigned_by=None):
    """
    Send an email to a user when they are assigned as a branch admin.
    """
    user = admin_profile.user
    branch = admin_profile.branch
    assigned_by_name = assigned_by.get_full_name() if assigned_by else 'System'
    context = {
        'branch_name': branch.branch_name if branch else 'N/A',
        'assigned_by_name': assigned_by_name,
        'assigned_at': timezone.now(),
    }
    html_content = render_to_string('emails/admin_assignment_notification.html', context)
    branch_name = branch.branch_name if branch else 'N/A'
    subject = f"You have been assigned as {branch_name} Branch Admin"
    to_email = user.email
    from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', 'clemmohloans@gmail.com')
    _send_email(subject, html_content, to_email, from_email)


def send_commission_awarded_email(commission):
    """
    Send an email to the admin when their commission is awarded.
    """
    admin = commission.admin
    user = admin.user
    context = {
        'loan_id': commission.loan.id,
        'commission_amount': commission.commission_amount,
        'commission_percentage': commission.commission_percentage,
        'awarded_at': commission.awarded_at or timezone.now(),
    }
    html_content = render_to_string('emails/commission_awarded_notification.html', context)
    subject = f"Commission Awarded for Loan #{commission.loan.id}"
    to_email = user.email
    from_email = 'clemmohloans@gmail.com'
    from .email_utils import _send_email
    _send_email(subject, html_content, to_email, from_email)
