"""
Decorators for automatic activity logging in the clemmoh-loans application.
"""

import functools
import time
from django.http import HttpRequest
from django.contrib.auth import get_user_model
from .utils import (
    log_activity, log_loan_activity, log_payment_activity, 
    log_user_activity, log_admin_activity, log_security_event,
    get_client_ip, get_user_agent
)

User = get_user_model()


def log_view_activity(action=None, description=None, severity='low'):
    """
    Decorator to log view-level activities automatically.
    
    Usage:
    @log_view_activity(action="loan_viewed", description="Loan details accessed")
    def loan_detail_view(request, loan_id):
        # view code
    """
    def decorator(view_func):
        @functools.wraps(view_func)
        def wrapper(request, *args, **kwargs):
            start_time = time.time()
            
            try:
                # Execute the view
                response = view_func(request, *args, **kwargs)
                
                # Log successful access
                log_activity(
                    user=request.user if hasattr(request, 'user') and request.user.is_authenticated else None,
                    action=action or f"{view_func.__name__}",
                    description=description or f"Accessed {view_func.__name__}",
                    metadata={
                        'view_name': view_func.__name__,
                        'args': list(args),
                        'kwargs': {k: v for k, v in kwargs.items() if not callable(v)},
                        'response_status': getattr(response, 'status_code', None),
                        'execution_time_ms': round((time.time() - start_time) * 1000, 2),
                        'severity': severity
                    },
                    request=request
                )
                
                return response
                
            except Exception as e:
                #lo Log failed access
                log_activity(
                    user=request.user if hasattr(request, 'user') and request.user.is_authenticated else None,
                    action=f"{action or view_func.__name__}_failed",
                    description=f"Failed to access {view_func.__name__}: {str(e)}",
                    metadata={
                        'view_name': view_func.__name__,
                        'error': str(e),
                        'error_type': type(e).__name__,
                        'args': list(args),
                        'kwargs': {k: v for k, v in kwargs.items() if not callable(v)},
                        'execution_time_ms': round((time.time() - start_time) * 1000, 2),
                        'severity': 'high'
                    },
                    request=request
                )
                raise
                
        return wrapper
    return decorator


def log_loan_operation(action=None, description=None):
    """
    Decorator to log loan-specific operations.
    
    Usage:
    @log_loan_operation(action="status_changed", description="Loan status updated")
    def update_loan_status(request, loan_id, new_status):
        # operation code
    """
    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            request = None
            user = None
            
            # Try to extract request and user from arguments
            for arg in args:
                if isinstance(arg, HttpRequest):
                    request = arg
                    if hasattr(arg, 'user') and arg.user.is_authenticated:
                        user = arg.user
                    break
                elif isinstance(arg, User):
                    user = arg
            
            # Look for loan in kwargs or try to get it from the function
            loan = kwargs.get('loan')
            loan_id = kwargs.get('loan_id') or kwargs.get('pk')
            
            try:
                # Execute the function
                result = func(*args, **kwargs)
                
                # Try to get loan object if we have an ID but no object
                if loan_id and not loan:
                    from loans.models import Loan
                    try:
                        loan = Loan.objects.get(pk=loan_id)
                    except Loan.DoesNotExist:
                        pass
                
                # Log the operation
                if loan:
                    log_loan_activity(
                        loan=loan,
                        action=action or func.__name__,
                        user=user,
                        description=description or f"Loan operation: {func.__name__}",
                        metadata={
                            'function_name': func.__name__,
                            'success': True,
                        },
                        request=request
                    )
                
                return result
                
            except Exception as e:
                # Log failed operation
                if loan or loan_id:
                    if loan_id and not loan:
                        from loans.models import Loan
                        try:
                            loan = Loan.objects.get(pk=loan_id)
                        except Loan.DoesNotExist:
                            pass
                    
                    if loan:
                        log_loan_activity(
                            loan=loan,
                            action=f"{action or func.__name__}_failed",
                            user=user,
                            description=f"Failed loan operation: {func.__name__} - {str(e)}",
                            metadata={
                                'function_name': func.__name__,
                                'error': str(e),
                                'error_type': type(e).__name__,
                                'success': False,
                            },
                            request=request
                        )
                raise
                
        return wrapper
    return decorator


def log_payment_operation(action=None, description=None):
    """
    Decorator to log payment-specific operations.
    
    Usage:
    @log_payment_operation(action="verified", description="Payment verification completed")
    def verify_payment(request, payment_id):
        # operation code
    """
    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            request = None
            user = None
            
            # Try to extract request and user from arguments
            for arg in args:
                if isinstance(arg, HttpRequest):
                    request = arg
                    if hasattr(arg, 'user') and arg.user.is_authenticated:
                        user = arg.user
                    break
                elif isinstance(arg, User):
                    user = arg
            
            # Look for payment in kwargs or try to get it from the function
            payment = kwargs.get('payment')
            payment_id = kwargs.get('payment_id') or kwargs.get('pk')
            
            try:
                # Execute the function
                result = func(*args, **kwargs)
                
                # Try to get payment object if we have an ID but no object
                if payment_id and not payment:
                    from payments.models import Payment
                    try:
                        payment = Payment.objects.get(pk=payment_id)
                    except Payment.DoesNotExist:
                        pass
                
                # Log the operation
                if payment:
                    log_payment_activity(
                        payment=payment,
                        action=action or func.__name__,
                        user=user,
                        description=description or f"Payment operation: {func.__name__}",
                        metadata={
                            'function_name': func.__name__,
                            'success': True,
                        },
                        request=request
                    )
                
                return result
                
            except Exception as e:
                # Log failed operation
                if payment or payment_id:
                    if payment_id and not payment:
                        from payments.models import Payment
                        try:
                            payment = Payment.objects.get(pk=payment_id)
                        except Payment.DoesNotExist:
                            pass
                    
                    if payment:
                        log_payment_activity(
                            payment=payment,
                            action=f"{action or func.__name__}_failed",
                            user=user,
                            description=f"Failed payment operation: {func.__name__} - {str(e)}",
                            metadata={
                                'function_name': func.__name__,
                                'error': str(e),
                                'error_type': type(e).__name__,
                                'success': False,
                            },
                            request=request
                        )
                raise
                
        return wrapper
    return decorator


def log_admin_operation(action=None, description=None, severity='medium'):
    """
    Decorator to log admin operations with elevated tracking.
    
    Usage:
    @log_admin_operation(action="user_deleted", description="User account deleted", severity="high")
    def delete_user_account(request, user_id):
        # operation code
    """
    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            request = None
            admin_user = None
            
            # Try to extract request and admin user from arguments
            for arg in args:
                if isinstance(arg, HttpRequest):
                    request = arg
                    if hasattr(arg, 'user') and arg.user.is_authenticated:
                        admin_user = arg.user
                    break
                elif isinstance(arg, User):
                    admin_user = arg
            
            try:
                # Execute the function
                result = func(*args, **kwargs)
                
                # Log the admin operation
                log_activity(
                    user=admin_user,
                    action=f"admin.{action or func.__name__}",
                    description=description or f"Admin operation: {func.__name__}",
                    metadata={
                        'function_name': func.__name__,
                        'admin_email': admin_user.email if admin_user else None,
                        'severity': severity,
                        'success': True,
                        'args_count': len(args),
                        'kwargs_keys': list(kwargs.keys()),
                    },
                    request=request
                )
                
                # Also log as security event if high severity
                if severity in ['high', 'critical']:
                    log_security_event(
                        event_type='admin_override',
                        severity=severity,
                        user=admin_user,
                        description=f"High-privilege admin operation: {description or func.__name__}",
                        metadata={
                            'function_name': func.__name__,
                            'operation_type': action or func.__name__,
                        },
                        request=request
                    )
                
                return result
                
            except Exception as e:
                # Log failed admin operation
                log_activity(
                    user=admin_user,
                    action=f"admin.{action or func.__name__}_failed",
                    description=f"Failed admin operation: {func.__name__} - {str(e)}",
                    metadata={
                        'function_name': func.__name__,
                        'admin_email': admin_user.email if admin_user else None,
                        'error': str(e),
                        'error_type': type(e).__name__,
                        'severity': 'high',
                        'success': False,
                    },
                    request=request
                )
                
                # Log as security event for failed admin operations
                log_security_event(
                    event_type='unauthorized_access',
                    severity='high',
                    user=admin_user,
                    description=f"Failed admin operation: {func.__name__} - {str(e)}",
                    metadata={
                        'function_name': func.__name__,
                        'operation_type': action or func.__name__,
                        'error': str(e),
                    },
                    request=request
                )
                
                raise
                
        return wrapper
    return decorator


def log_security_sensitive(event_type=None, description=None, severity='high'):
    """
    Decorator for security-sensitive operations that should always be logged.
    
    Usage:
    @log_security_sensitive(event_type="data_export", description="Bulk data export", severity="critical")
    def export_user_data(request):
        # operation code
    """
    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            request = None
            user = None
            
            # Try to extract request and user from arguments
            for arg in args:
                if isinstance(arg, HttpRequest):
                    request = arg
                    if hasattr(arg, 'user') and arg.user.is_authenticated:
                        user = arg.user
                    break
                elif isinstance(arg, User):
                    user = arg
            
            # Pre-log the attempt
            log_security_event(
                event_type=f"{event_type or func.__name__}_attempt",
                severity=severity,
                user=user,
                description=f"Attempting security-sensitive operation: {description or func.__name__}",
                metadata={
                    'function_name': func.__name__,
                    'attempt_time': time.time(),
                },
                request=request
            )
            
            start_time = time.time()
            
            try:
                # Execute the function
                result = func(*args, **kwargs)
                
                # Log successful completion
                log_security_event(
                    event_type=event_type or func.__name__,
                    severity=severity,
                    user=user,
                    description=f"Completed security-sensitive operation: {description or func.__name__}",
                    metadata={
                        'function_name': func.__name__,
                        'success': True,
                        'execution_time_seconds': round(time.time() - start_time, 3),
                    },
                    request=request
                )
                
                return result
                
            except Exception as e:
                # Log failed attempt
                log_security_event(
                    event_type=f"{event_type or func.__name__}_failed",
                    severity='critical',
                    user=user,
                    description=f"FAILED security-sensitive operation: {description or func.__name__} - {str(e)}",
                    metadata={
                        'function_name': func.__name__,
                        'error': str(e),
                        'error_type': type(e).__name__,
                        'success': False,
                        'execution_time_seconds': round(time.time() - start_time, 3),
                    },
                    request=request
                )
                
                raise
                
        return wrapper
    return decorator


def log_bulk_operation(operation_type=None, description=None):
    """
    Decorator for bulk operations that affect multiple records.
    
    Usage:
    @log_bulk_operation(operation_type="loan_status_update", description="Bulk loan status change")
    def bulk_update_loan_status(request, loan_ids, new_status):
        # operation code
    """
    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            request = None
            user = None
            
            # Try to extract request and user from arguments
            for arg in args:
                if isinstance(arg, HttpRequest):
                    request = arg
                    if hasattr(arg, 'user') and arg.user.is_authenticated:
                        user = arg.user
                    break
                elif isinstance(arg, User):
                    user = arg
            
            start_time = time.time()
            
            try:
                # Execute the function
                result = func(*args, **kwargs)
                
                # Determine affected count
                affected_count = None
                if hasattr(result, 'count') or hasattr(result, '__len__'):
                    try:
                        affected_count = len(result)
                    except:
                        pass
                
                # Log the bulk operation
                log_activity(
                    user=user,
                    action=f"bulk.{operation_type or func.__name__}",
                    description=description or f"Bulk operation: {func.__name__}",
                    metadata={
                        'function_name': func.__name__,
                        'operation_type': operation_type or func.__name__,
                        'affected_count': affected_count,
                        'execution_time_seconds': round(time.time() - start_time, 3),
                        'success': True,
                    },
                    request=request
                )
                
                # Also log as security event for large bulk operations
                if affected_count and affected_count > 10:
                    log_security_event(
                        event_type='bulk_operation',
                        severity='medium',
                        user=user,
                        description=f"Large bulk operation completed: {affected_count} records affected",
                        metadata={
                            'operation_type': operation_type or func.__name__,
                            'affected_count': affected_count,
                        },
                        request=request
                    )
                
                return result
                
            except Exception as e:
                # Log failed bulk operation
                log_activity(
                    user=user,
                    action=f"bulk.{operation_type or func.__name__}_failed",
                    description=f"Failed bulk operation: {func.__name__} - {str(e)}",
                    metadata={
                        'function_name': func.__name__,
                        'operation_type': operation_type or func.__name__,
                        'error': str(e),
                        'error_type': type(e).__name__,
                        'execution_time_seconds': round(time.time() - start_time, 3),
                        'success': False,
                    },
                    request=request
                )
                
                raise
                
        return wrapper
    return decorator