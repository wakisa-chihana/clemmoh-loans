"""
Celery tasks for PayChangu payment verification.

These tasks handle background payment verification and can be scheduled
to run periodically to ensure payments are processed even if the initial
webhook fails or the user's network connection is lost.
"""

import logging
from celery import shared_task
from django.utils import timezone
from .services import paychangu_service
from .models import PaymentWebhook

logger = logging.getLogger(__name__)


@shared_task(
    bind=True,
    autoretry_for=(Exception,),
    retry_kwargs={'max_retries': 5, 'countdown': 10},
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
    name='payments.verify_payment',
    time_limit=30,
    soft_time_limit=25
)
def verify_payment_task(self, tx_ref, max_retries=5):
    """
    Celery task to verify a specific payment with exponential backoff.
    
    Args:
        tx_ref: Transaction reference to verify
        max_retries: Maximum retry attempts
        
    Returns:
        dict: Verification result
    """
    try:
        logger.info(f"Starting payment verification task for tx_ref: {tx_ref} (Celery attempt {self.request.retries + 1})")
        
        success, message = paychangu_service.verify_and_process_payment(tx_ref, max_retries=max_retries)
        
        result = {
            'tx_ref': tx_ref,
            'success': success,
            'message': message,
            'verified_at': timezone.now().isoformat(),
            'celery_attempts': self.request.retries + 1
        }
        
        if success:
            logger.info(f"Payment verification successful: {tx_ref}")
        else:
            logger.warning(f"Payment verification failed: {tx_ref} - {message}")
            
            # Don't retry if it's a permanent failure
            if 'permanent' in message.lower() or 'max attempts' in message.lower():
                logger.info(f"Not retrying {tx_ref} due to permanent failure")
                return result
        
        return result
        
    except Exception as exc:
        logger.error(f"Payment verification task failed for {tx_ref}: {str(exc)}")
        
        # Update webhook with error information
        try:
            webhook = PaymentWebhook.objects.filter(tx_ref=tx_ref).first()
            if webhook:
                webhook.processing_errors = f"Celery task error: {str(exc)}"
                webhook.save(update_fields=['processing_errors'])
        except Exception as save_error:
            logger.error(f"Failed to update webhook error: {save_error}")
        
        # Reraise for Celery retry mechanism with exponential backoff
        raise self.retry(exc=exc, countdown=min(60 * (2 ** self.request.retries), 600))


@shared_task(
    bind=True,
    autoretry_for=(Exception,),
    retry_kwargs={'max_retries': 2, 'countdown': 300},
    name='payments.background_verify_payments'
)
def background_verify_payments_task(self, hours_back=24):
    """
    Celery task for background payment verification.
    
    Args:
        hours_back: How many hours back to check for unverified payments
        
    Returns:
        dict: Verification results summary
    """
    try:
        logger.info(f"Starting background payment verification for last {hours_back} hours")
        
        results = paychangu_service.background_verify_payments(hours_back)
        
        logger.info(f"Background verification completed: {results}")
        
        return {
            'completed_at': timezone.now().isoformat(),
            'hours_back': hours_back,
            'results': results
        }
        
    except Exception as exc:
        logger.error(f"Background payment verification task failed: {str(exc)}")
        raise self.retry(exc=exc)


@shared_task(name='payments.schedule_payment_verification')
def schedule_payment_verification_task(tx_ref, delay_seconds=300):
    """
    Schedule a payment verification task to run after a delay.
    
    This is useful for payments that might take time to appear in PayChangu's system.
    
    Args:
        tx_ref: Transaction reference to verify
        delay_seconds: Delay before running verification (default: 5 minutes)
    """
    try:
        logger.info(f"Scheduling payment verification for {tx_ref} in {delay_seconds} seconds")
        
        # Schedule the verification task
        verify_payment_task.apply_async(
            args=[tx_ref],
            countdown=delay_seconds
        )
        
        return {
            'tx_ref': tx_ref,
            'scheduled_at': timezone.now().isoformat(),
            'delay_seconds': delay_seconds
        }
        
    except Exception as exc:
        logger.error(f"Failed to schedule payment verification for {tx_ref}: {str(exc)}")
        raise


@shared_task(name='payments.retry_failed_verifications')
def retry_failed_verifications_task():
    """
    Retry failed payment verifications that haven't exceeded max attempts.
    """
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
            verify_payment_task.delay(webhook.tx_ref)
        
        logger.info(f"Scheduled {results['total_retried']} payment verifications for retry")
        
        return results
        
    except Exception as exc:
        logger.error(f"Failed to retry payment verifications: {str(exc)}")
        raise


# Periodic task configuration (add to CELERY_BEAT_SCHEDULE in settings.py)
"""
CELERY_BEAT_SCHEDULE = {
    'background-payment-verification': {
        'task': 'payments.background_verify_payments',
        'schedule': crontab(minute='*/30'),  # Run every 30 minutes
        'args': (24,)  # Check last 24 hours
    },
    'retry-failed-verifications': {
        'task': 'payments.retry_failed_verifications',
        'schedule': crontab(minute=0, hour='*/2'),  # Run every 2 hours
    },
}
"""