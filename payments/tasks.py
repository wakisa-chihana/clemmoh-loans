"""
Django background tasks for PayChangu payment verification.

These tasks handle background payment verification and can be scheduled
to run periodically to ensure payments are processed even if the initial
webhook fails or the user's network connection is lost.
"""

import logging
from background_task import background
from django.utils import timezone
from .services import paychangu_service
from .models import PaymentWebhook
from logs.utils import log_background_task
import time

logger = logging.getLogger(__name__)


@background
def verify_payment_task(tx_ref, max_retries=5):
    """
    Django background task to verify a specific payment.
    
    Args:
        tx_ref: Transaction reference to verify
        max_retries: Maximum retry attempts
        
    Returns:
        dict: Verification result
    """
    start_time = time.time()
    
    # Create background task audit entry
    task_audit = log_background_task(
        task_name='verify_payment_task',
        status='running',
        parameters={
            'tx_ref': tx_ref,
            'max_retries': max_retries
        }
    )
    
    try:
        logger.info(f"Starting payment verification task for tx_ref: {tx_ref}")
        
        success, message = paychangu_service.verify_and_process_payment(tx_ref, max_retries=max_retries)
        
        result = {
            'tx_ref': tx_ref,
            'success': success,
            'message': message,
            'verified_at': timezone.now().isoformat(),
        }
        
        # Update task audit with results
        execution_time = int((time.time() - start_time) * 1000)
        task_audit.mark_completed(
            result_summary=result,
            execution_time_ms=execution_time
        )
        
        if success:
            logger.info(f"Payment verification successful: {tx_ref}")
        else:
            logger.warning(f"Payment verification failed: {tx_ref} - {message}")
            
        return result
        
    except Exception as exc:
        execution_time = int((time.time() - start_time) * 1000)
        task_audit.mark_failed(
            error_details=str(exc),
            execution_time_ms=execution_time
        )
        
        logger.error(f"Payment verification task failed for {tx_ref}: {str(exc)}")
        
        # Update webhook with error information
        try:
            webhook = PaymentWebhook.objects.filter(tx_ref=tx_ref).first()
            if webhook:
                webhook.processing_errors = f"Task error: {str(exc)}"
                webhook.save(update_fields=['processing_errors'])
        except Exception as save_error:
            logger.error(f"Failed to update webhook error: {save_error}")
        
        raise exc


@background
def background_verify_payments_task(hours_back=24):
    """
    Django background task for background payment verification.
    
    Args:
        hours_back: How many hours back to check for unverified payments
        
    Returns:
        dict: Verification results summary
    """
    start_time = time.time()
    
    # Create background task audit entry
    task_audit = log_background_task(
        task_name='background_verify_payments_task',
        status='running',
        parameters={
            'hours_back': hours_back
        }
    )
    
    try:
        logger.info(f"Starting background payment verification for last {hours_back} hours")
        
        results = paychangu_service.background_verify_payments(hours_back)
        
        # Update task audit with results
        execution_time = int((time.time() - start_time) * 1000)
        task_audit.mark_completed(
            result_summary={
                'completed_at': timezone.now().isoformat(),
                'hours_back': hours_back,
                'results': results
            },
            execution_time_ms=execution_time
        )
        
        logger.info(f"Background verification completed: {results}")
        
        return {
            'completed_at': timezone.now().isoformat(),
            'hours_back': hours_back,
            'results': results
        }
        
    except Exception as exc:
        execution_time = int((time.time() - start_time) * 1000)
        task_audit.mark_failed(
            error_details=str(exc),
            execution_time_ms=execution_time
        )
        
        logger.error(f"Background payment verification task failed: {str(exc)}")
        raise exc


@background
def schedule_payment_verification_task(tx_ref, delay_seconds=300):
    """
    Django background task to schedule payment verification with delay.
    
    Args:
        tx_ref: Transaction reference to verify
        delay_seconds: Delay before running verification (default: 5 minutes)
    """
    try:
        logger.info(f"Scheduling payment verification for {tx_ref} in {delay_seconds} seconds")
        
        # Schedule the verification task (using Django's task system)
        import time
        time.sleep(delay_seconds)  # Simple delay - for production, use proper scheduling
        verify_payment_task.enqueue(tx_ref)
        
        return {
            'tx_ref': tx_ref,
            'scheduled_at': timezone.now().isoformat(),
            'delay_seconds': delay_seconds
        }
        
    except Exception as exc:
        logger.error(f"Failed to schedule payment verification for {tx_ref}: {str(exc)}")
        raise
        raise


@background
def retry_failed_verifications_task():
    """
    Retry failed payment verifications that haven't exceeded max attempts.
    """
    start_time = time.time()
    
    # Create background task audit entry
    task_audit = log_background_task(
        task_name='retry_failed_verifications_task',
        status='running'
    )
    
    try:
        logger.info("Starting retry of failed payment verifications")
        
        # Get failed verifications that can be retried
        cutoff_time = timezone.now() - timezone.timedelta(hours=48)
        
        failed_webhooks = PaymentWebhook.objects.filter(
            created_at__gte=cutoff_time,
            verification_status='verification_failed',
            verification_attempts__lt=5,
            status__in=['successful', 'completed']
        )
        
        results = {
            'total_retried': 0,
            'success': 0,
            'failed': 0
        }
        
        for webhook in failed_webhooks:
            results['total_retried'] += 1
            
            # Schedule individual verification
            verify_payment_task.enqueue(webhook.tx_ref)
        
        # Update task audit with results
        execution_time = int((time.time() - start_time) * 1000)
        task_audit.mark_completed(
            result_summary=results,
            execution_time_ms=execution_time
        )
        
        logger.info(f"Scheduled {results['total_retried']} payment verifications for retry")
        
        return results
        
    except Exception as exc:
        execution_time = int((time.time() - start_time) * 1000)
        task_audit.mark_failed(
            error_details=str(exc),
            execution_time_ms=execution_time
        )
        
        logger.error(f"Failed to retry payment verifications: {str(exc)}")
        raise


# Periodic task configuration (use cron jobs instead of Celery Beat)
"""
For production, set up cron jobs to run these tasks:

# Run background payment verification every 30 minutes
*/30 * * * * /path/to/python manage.py shell -c "from payments.tasks import background_verify_payments_task; background_verify_payments_task.enqueue(24)"

# Run retry failed verifications every 2 hours
0 */2 * * * /path/to/python manage.py shell -c "from payments.tasks import retry_failed_verifications_task; retry_failed_verifications_task.enqueue()"
"""