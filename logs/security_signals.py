"""
Security Event Signal Handlers

This module contains signal handlers specifically for security-related events
that need to be monitored and audited for compliance and security purposes.
"""

from django.db.models.signals import post_save, pre_save, post_delete
from django.dispatch import receiver
from django.contrib.auth.signals import (
    user_logged_in, user_login_failed, user_logged_out,
    user_logged_in, user_login_failed
)
from django.contrib.admin.models import LogEntry
from django.utils import timezone
from datetime import timedelta

from users.models import User, AdminProfile, UserDocument, Device
from loans.models import Loan
from payments.models import Payment, PaymentWebhook
from .models import SecurityAudit
from .utils import log_security_event, get_client_ip, get_user_agent


# Track failed login attempts for account lockout
@receiver(user_login_failed)
def track_failed_login_attempts(sender, credentials, request, **kwargs):
    """Track consecutive failed login attempts and trigger security alerts"""
    try:
        username = credentials.get('username') or credentials.get('email')
        if not username:
            return
            
        ip = get_client_ip(request)
        user_agent = get_user_agent(request)
        
        # Try to find the user
        user = None
        try:
            user = User.objects.get(email=username)
        except User.DoesNotExist:
            pass
        
        # Log the failed attempt
        log_security_event(
            event_type='login_failed',
            severity='medium',
            user=user,
            description=f'Failed login attempt for {username}',
            metadata={
                'username': username,
                'user_exists': user is not None,
                'ip_address': ip,
                'user_agent': user_agent
            },
            request=request
        )
        
        # Track failed attempts for existing users
        if user:
            user.failed_logins += 1
            
            # Lock account after 5 failed attempts
            if user.failed_logins >= 5:
                user.locked = True
                user.save()
                
                log_security_event(
                    event_type='account_locked',
                    severity='high',
                    user=user,
                    description=f'Account locked due to {user.failed_logins} failed login attempts',
                    metadata={
                        'failed_attempts': user.failed_logins,
                        'locked_automatically': True
                    },
                    request=request
                )
                
                SecurityAudit.objects.create(
                    user=user,
                    event_type='account_locked',
                    severity='high',
                    description=f'Account automatically locked after {user.failed_logins} failed login attempts',
                    ip_address=ip,
                    user_agent=user_agent,
                    metadata={
                        'failed_attempts': user.failed_logins,
                        'auto_lock': True
                    }
                )
            else:
                user.save()
    except Exception as e:
        print(f"Error tracking failed login: {e}")


@receiver(user_logged_in)
def track_successful_login(sender, request, user, **kwargs):
    """Track successful logins and reset failed attempts"""
    try:
        # Reset failed login counter
        if user.failed_logins > 0:
            user.failed_logins = 0
            user.save()
        
        # Log successful login for security tracking
        log_security_event(
            event_type='login_failed',  # This will be handled by existing signal
            severity='low',
            user=user,
            description=f'Successful login for {user.email}',
            metadata={
                'login_method': 'standard',
                'failed_attempts_reset': True
            },
            request=request
        )
        
        # Track device for new devices
        if hasattr(request, 'META'):
            user_agent = get_user_agent(request)
            ip = get_client_ip(request)
            
            # Create device fingerprint (simplified)
            device_info = f"{user_agent}_{ip}"
            import hashlib
            device_hash = hashlib.md5(device_info.encode()).hexdigest()
            
            try:
                device, created = Device.objects.get_or_create(
                    user=user,
                    device_hash=device_hash,
                    defaults={
                        'device_name': 'Unknown Device',
                        'ip_address': ip,
                        'last_seen': timezone.now(),
                        'metadata': {
                            'user_agent': user_agent,
                            'first_login': timezone.now().isoformat()
                        }
                    }
                )
                
                if created:
                    log_security_event(
                        event_type='suspicious_activity',
                        severity='medium',
                        user=user,
                        description=f'Login from new device: {device_hash[:8]}...',
                        metadata={
                            'device_hash': device_hash,
                            'new_device': True,
                            'device_info': device_info[:100]
                        },
                        request=request
                    )
                else:
                    device.last_seen = timezone.now()
                    device.save(update_fields=['last_seen'])
            except Exception as e:
                # Handle race condition where device was created by another request
                # Silently skip if device tracking fails - don't block login
                import sys
                print(f"Warning: Device tracking failed (race condition): {e}", file=sys.stderr)


@receiver(post_save, sender=User)
def track_user_profile_changes(sender, instance, created, **kwargs):
    """Track changes to user profiles for security monitoring"""
    try:
        if created:
            # New user registration
            log_security_event(
                event_type='suspicious_activity',
                severity='low',
                user=instance,
                description=f'New user registered: {instance.email}',
                metadata={
                    'registration_method': 'standard',
                    'user_id': str(instance.pk)
                }
            )
        else:
            # Check for sensitive field changes
            if hasattr(instance, '_original_email') and instance._original_email != instance.email:
                log_security_event(
                    event_type='email_change',
                    severity='medium',
                    user=instance,
                    description=f'Email changed from {instance._original_email} to {instance.email}',
                    metadata={
                        'old_email': instance._original_email,
                        'new_email': instance.email
                    }
                )
            
            # Track account status changes
            if hasattr(instance, '_original_is_active') and instance._original_is_active != instance.is_active:
                log_security_event(
                    event_type='account_locked' if not instance.is_active else 'suspicious_activity',
                    severity='high' if not instance.is_active else 'medium',
                    user=instance,
                    description=f'Account status changed: {"deactivated" if not instance.is_active else "activated"}',
                    metadata={
                        'old_status': instance._original_is_active,
                        'new_status': instance.is_active
                    }
                )
    except Exception as e:
        print(f"Error tracking user profile changes: {e}")


@receiver(pre_save, sender=User)
def capture_user_original_values(sender, instance, **kwargs):
    """Capture original values for comparison in post_save"""
    try:
        if instance.pk:
            original = User.objects.get(pk=instance.pk)
            instance._original_email = original.email
            instance._original_is_active = original.is_active
    except User.DoesNotExist:
        pass
    except Exception as e:
        print(f"Error capturing original user values: {e}")


@receiver(post_save, sender=Loan)
def track_loan_security_events(sender, instance, created, **kwargs):
    """Track loan-related security events"""
    try:
        if created:
            # Large loan applications
            if instance.amount > 100000:  # Adjust threshold as needed
                log_security_event(
                    event_type='suspicious_activity',
                    severity='medium',
                    user=instance.user,
                    description=f'Large loan application: MWK {instance.amount:,.2f}',
                    metadata={
                        'loan_id': instance.pk,
                        'amount': float(instance.amount),
                        'threshold_exceeded': True
                    }
                )
        else:
            # Status changes to sensitive states
            if hasattr(instance, '_original_status'):
                if instance._original_status != instance.status:
                    if instance.status in ['approved', 'defaulted', 'cancelled']:
                        log_security_event(
                            event_type='suspicious_activity',
                            severity='medium',
                            user=instance.user,
                            description=f'Loan status changed from {instance._original_status} to {instance.status}',
                            metadata={
                                'loan_id': instance.pk,
                                'old_status': instance._original_status,
                                'new_status': instance.status,
                                'admin_email': instance.admin.email if instance.admin else None
                            }
                        )
    except Exception as e:
        print(f"Error tracking loan security events: {e}")


@receiver(pre_save, sender=Loan)
def capture_loan_original_values(sender, instance, **kwargs):
    """Capture original loan values for comparison"""
    try:
        if instance.pk:
            original = Loan.objects.get(pk=instance.pk)
            instance._original_status = original.status
    except Loan.DoesNotExist:
        pass
    except Exception as e:
        print(f"Error capturing original loan values: {e}")


@receiver(post_save, sender=Payment)
def track_payment_security_events(sender, instance, created, **kwargs):
    """Track payment-related security events"""
    try:
        if created:
            # Large payments
            if instance.amount > 50000:  # Adjust threshold as needed
                log_security_event(
                    event_type='suspicious_activity',
                    severity='medium',
                    user=instance.loan.user if instance.loan else None,
                    description=f'Large payment received: MWK {instance.amount:,.2f}',
                    metadata={
                        'payment_id': instance.pk,
                        'amount': float(instance.amount),
                        'loan_id': instance.loan.pk if instance.loan else None,
                        'threshold_exceeded': True
                    }
                )
        
        # Failed payments
        if instance.status == 'failed':
            log_security_event(
                event_type='suspicious_activity',
                severity='low',
                user=instance.loan.user if instance.loan else None,
                description=f'Payment failed: {instance.transaction_id}',
                metadata={
                    'payment_id': instance.pk,
                    'transaction_id': instance.transaction_id,
                    'amount': float(instance.amount)
                }
            )
    except Exception as e:
        print(f"Error tracking payment security events: {e}")


@receiver(post_save, sender=UserDocument)
def track_document_security_events(sender, instance, created, **kwargs):
    """Track document-related security events"""
    try:
        if created:
            log_security_event(
                event_type='data_export',  # Document upload can be considered data input
                severity='low',
                user=instance.user,
                description=f'Document uploaded: {instance.document_type}',
                metadata={
                    'document_id': str(instance.pk),
                    'document_type': instance.document_type,
                    'file_size': instance.file_size
                }
            )
        elif hasattr(instance, '_original_status') and instance._original_status != instance.status:
            # Document status changes
            if instance.status in ['approved', 'rejected']:
                log_security_event(
                    event_type='admin_override' if instance.status == 'approved' else 'suspicious_activity',
                    severity='medium',
                    user=instance.reviewed_by,
                    description=f'Document {instance.status}: {instance.document_type} for {instance.user.email}',
                    metadata={
                        'document_id': str(instance.pk),
                        'document_type': instance.document_type,
                        'target_user': instance.user.email,
                        'old_status': instance._original_status,
                        'new_status': instance.status
                    }
                )
    except Exception as e:
        print(f"Error tracking document security events: {e}")


@receiver(pre_save, sender=UserDocument)
def capture_document_original_values(sender, instance, **kwargs):
    """Capture original document values for comparison"""
    try:
        if instance.pk:
            original = UserDocument.objects.get(pk=instance.pk)
            instance._original_status = original.status
    except UserDocument.DoesNotExist:
        pass
    except Exception as e:
        print(f"Error capturing original document values: {e}")


@receiver(post_delete)
def track_deletion_events(sender, instance, **kwargs):
    """Track deletion of sensitive records"""
    try:
        sensitive_models = [User, Loan, Payment, UserDocument, AdminProfile]
        
        if sender in sensitive_models:
            log_security_event(
                event_type='admin_override',
                severity='high',
                description=f'{sender.__name__} record deleted',
                metadata={
                    'model': sender.__name__,
                    'instance_id': str(instance.pk) if hasattr(instance, 'pk') else 'unknown',
                    'deletion_time': timezone.now().isoformat()
                }
            )
    except Exception as e:
        print(f"Error tracking deletion events: {e}")


# Cleanup old security audit records periodically
def cleanup_old_security_audits():
    """Clean up security audit records older than 1 year"""
    try:
        cutoff_date = timezone.now() - timedelta(days=365)
        old_audits = SecurityAudit.objects.filter(created_at__lt=cutoff_date, resolved=True)
        count = old_audits.count()
        old_audits.delete()
        
        log_security_event(
            event_type='data_export',  # Cleanup can be considered data management
            severity='low',
            description=f'Cleaned up {count} old security audit records',
            metadata={
                'cleanup_count': count,
                'cutoff_date': cutoff_date.isoformat(),
                'automated_cleanup': True
            }
        )
    except Exception as e:
        print(f"Error cleaning up security audits: {e}")