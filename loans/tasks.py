"""
Celery tasks for loans application.
Handles background processing with reliable retry logic and monitoring.
"""

import logging
import time
from decimal import Decimal
from datetime import timedelta

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.utils import timezone
from django.db import transaction

from loans.services.penalty_rescheduling_service import PenaltyReschedulingService
from logs.utils import log_activity, log_background_task

logger = logging.getLogger(__name__)


@shared_task(
    bind=True,
    max_retries=3,
    default_retry_delay=300,  # Retry after 5 minutes
    time_limit=1800,  # Hard timeout: 30 minutes
    soft_time_limit=1500,  # Soft timeout: 25 minutes
    acks_late=True,
)
def apply_daily_penalties_celery(self):
    """
    Celery task to apply daily penalties to overdue loans.
    
    Features:
    - Automatic retry on failure (up to 3 times)
    - Timeout protection (30 min hard limit)
    - Comprehensive logging and monitoring
    - Error tracking and alerts
    - Graceful degradation
    
    Args:
        self: Celery task instance for retry capability
        
    Returns:
        dict: Task result with execution metrics
    """
    start_time = time.time()
    task_id = self.request.id
    retry_count = self.request.retries
    
    logger.info(f"=== PENALTY PROCESS STARTED === [Task ID: {task_id}, Retry: {retry_count}]")
    
    # Create background task audit entry
    try:
        task_audit = log_background_task(
            task_name='apply_daily_penalties_celery',
            status='started',
            task_id=task_id,
            retry_count=retry_count
        )
    except Exception as audit_error:
        logger.error(f"Failed to create task audit: {audit_error}")
        task_audit = None
    
    try:
        # Log the automated execution
        log_activity(
            action='penalty_process_started',
            description='Penalty processing started via Celery',
            metadata={
                'task_id': task_id,
                'retry_count': retry_count,
                'processor': 'celery',
                'timestamp': timezone.now().isoformat(),
            }
        )
        
        # Execute penalty processing
        with transaction.atomic():
            result = PenaltyReschedulingService.apply_daily_penalties()
        
        # Extract metrics
        penalties_count = len(result.get('penalties_applied', []))
        reschedulings_count = len(result.get('reschedulings_triggered', []))
        analysis = result.get('analysis', {})
        success_rate = result.get('success_rate', 100)
        processing_errors = result.get('processing_errors', [])
        
        # Calculate execution time
        execution_time_ms = int((time.time() - start_time) * 1000)
        
        # Log success
        logger.info(f"✓ PENALTY PROCESS COMPLETED SUCCESSFULLY")
        logger.info(f"  Duration: {execution_time_ms}ms")
        logger.info(f"  Penalties Applied: {penalties_count}")
        logger.info(f"  Reschedulings Triggered: {reschedulings_count}")
        logger.info(f"  Success Rate: {success_rate}%")
        
        # Update task audit with success
        if task_audit:
            try:
                task_audit.mark_completed(
                    status='completed',
                    result_summary={
                        'penalties_applied': penalties_count,
                        'reschedulings_triggered': reschedulings_count,
                        'execution_time_ms': execution_time_ms,
                        'success_rate': float(success_rate),
                    }
                )
            except Exception as audit_error:
                logger.error(f"Failed to update task audit: {audit_error}")
        
        # Log comprehensive success activity
        log_activity(
            action='penalty_process_completed',
            description=f'Penalty processing completed successfully in {execution_time_ms}ms',
            metadata={
                'task_id': task_id,
                'penalty_count': penalties_count,
                'rescheduling_count': reschedulings_count,
                'execution_time_ms': execution_time_ms,
                'success_rate': float(success_rate),
                'processor': 'celery',
                'processing_errors': processing_errors if processing_errors else None,
                'analysis': {
                    'loans_processed': analysis.get('total_processed', 0),
                    'loans_skipped': analysis.get('total_skipped', 0),
                    'loans_errored': len(processing_errors),
                }
            }
        )
        
        # Return comprehensive result
        return {
            'status': 'success',
            'task_id': task_id,
            'penalties_applied': penalties_count,
            'reschedulings_triggered': reschedulings_count,
            'execution_time_ms': execution_time_ms,
            'success_rate': float(success_rate),
            'retry_count': retry_count,
            'timestamp': timezone.now().isoformat(),
        }
        
    except SoftTimeLimitExceeded:
        """Handle soft timeout - graceful shutdown requested."""
        execution_time_ms = int((time.time() - start_time) * 1000)
        logger.warning(f"⚠ PENALTY PROCESS SOFT TIMEOUT (exceeded 25 min) [Task ID: {task_id}]")
        
        if task_audit:
            try:
                task_audit.mark_failed(
                    error_message='Soft timeout - processing took too long',
                    error_type='SoftTimeLimitExceeded'
                )
            except Exception:
                pass
        
        log_activity(
            action='penalty_process_timeout',
            description=f'Penalty processing exceeded soft time limit after {execution_time_ms}ms',
            metadata={
                'task_id': task_id,
                'execution_time_ms': execution_time_ms,
                'error_type': 'SoftTimeLimitExceeded',
                'processor': 'celery'
            }
        )
        
        # Retry without exception - let it complete
        return {
            'status': 'timeout_soft',
            'task_id': task_id,
            'execution_time_ms': execution_time_ms,
            'message': 'Processing exceeded soft time limit'
        }
        
    except Exception as exc:
        """Handle exceptions with retry logic."""
        execution_time_ms = int((time.time() - start_time) * 1000)
        error_message = str(exc)
        error_type = type(exc).__name__
        
        logger.error(f"✗ PENALTY PROCESS FAILED [Task ID: {task_id}]")
        logger.error(f"  Error: {error_message}")
        logger.error(f"  Type: {error_type}")
        logger.error(f"  Duration: {execution_time_ms}ms")
        logger.error(f"  Retry: {retry_count}/3")
        
        if task_audit:
            try:
                task_audit.mark_failed(
                    error_message=error_message[:500],  # Truncate long errors
                    error_type=error_type
                )
            except Exception:
                pass
        
        # Log failure activity
        log_activity(
            action='penalty_process_failed',
            description=f'Penalty processing failed after {execution_time_ms}ms: {error_message[:200]}',
            metadata={
                'task_id': task_id,
                'error': error_message[:500],
                'error_type': error_type,
                'execution_time_ms': execution_time_ms,
                'retry_count': retry_count,
                'processor': 'celery'
            }
        )
        
        # Retry with exponential backoff if retries available
        if retry_count < 3:
            retry_delay = 300 * (2 ** retry_count)  # 5min, 10min, 20min backoff
            logger.info(f"Retrying task in {retry_delay}s (attempt {retry_count + 1}/3)")
            raise self.retry(exc=exc, countdown=retry_delay)
        else:
            # Max retries exceeded
            logger.error(f"✗ PENALTY PROCESS EXHAUSTED ALL RETRIES [Task ID: {task_id}]")
            
            log_activity(
                action='penalty_process_max_retries_exceeded',
                description='Penalty processing failed after 3 retry attempts',
                metadata={
                    'task_id': task_id,
                    'final_error': error_message[:500],
                    'error_type': error_type,
                }
            )
            
            return {
                'status': 'failed',
                'task_id': task_id,
                'error': error_message,
                'error_type': error_type,
                'execution_time_ms': execution_time_ms,
                'retry_count': retry_count,
                'message': 'Task failed after 3 retry attempts',
            }


# Import for old background_task interface (backward compatibility)
from background_task import background

@background()
def apply_daily_penalties_task():
    """
    Legacy background task for backward compatibility.
    Delegates to Celery task.
    """
    logger.warning("Using legacy background_task - migrate to Celery")
    return apply_daily_penalties_celery.apply_async()

            result_summary={
                'penalties_applied': penalties_count,
                'reschedulings_triggered': reschedulings_count,
                'success_rate': success_rate,
                'total_loans_checked': analysis['total_loans_checked'],
                'processing_errors_count': len(processing_errors)
            },
            execution_time_ms=execution_time
        )

        # Log results
        log_activity(
            action='automated_penalty_completed',
            description=f'Automated penalty run completed: {penalties_count} penalties, {reschedulings_count} reschedulings, {success_rate:.1f}% success',
            metadata={
                'scheduler': 'django_background',
                'penalties_applied': penalties_count,
                'reschedulings_triggered': reschedulings_count,
                'success_rate': success_rate,
                'processing_errors': len(processing_errors),
                'process_id': result.get('process_id'),
                'total_loans_checked': analysis['total_loans_checked'],
                'task_audit_id': task_audit.id
            }
        )

        logger.info(f"Penalty application task completed: {penalties_count} penalties, {reschedulings_count} reschedulings")

        return {
            'success': True,
            'penalties_applied': penalties_count,
            'reschedulings_triggered': reschedulings_count,
            'success_rate': success_rate,
            'total_loans_checked': analysis['total_loans_checked']
        }

    except Exception as exc:
        execution_time = int((time.time() - start_time) * 1000)
        task_audit.mark_failed(
            error_details=str(exc),
            execution_time_ms=execution_time
        )
        
        logger.error(f"Penalty application task failed: {str(exc)}")

        # Log the failure
        log_activity(
            action='automated_penalty_error',
            description=f'Automated penalty processing failed: {str(exc)}',
            metadata={
                'scheduler': 'django_background',
                'error': str(exc),
                'error_type': type(exc).__name__,
                'task_audit_id': task_audit.id
            }
        )

        # Re-raise the exception
        raise exc


@background
def apply_manual_penalties_task(loan_ids=None, processing_date=None, apply_penalties=True,
                               trigger_rescheduling=True, max_penalty_days=None,
                               grace_period_days=None, force_processing=False, user_id=None):
    """
    Celery task to apply penalties manually with custom parameters.
    Can be called from web interface or API.
    """
    start_time = time.time()
    
    # Get user if provided
    from django.contrib.auth import get_user_model
    User = get_user_model()
    user = None
    if user_id:
        try:
            user = User.objects.get(id=user_id)
        except User.DoesNotExist:
            pass

    # Create background task audit entry
    task_audit = log_background_task(
        task_name='apply_manual_penalties_task',
        user=user,
        status='running',
        parameters={
            'loan_ids': loan_ids,
            'processing_date': str(processing_date) if processing_date else None,
            'apply_penalties': apply_penalties,
            'trigger_rescheduling': trigger_rescheduling,
            'max_penalty_days': max_penalty_days,
            'grace_period_days': grace_period_days,
            'force_processing': force_processing,
            'user_id': user_id
        }
    )
    
    try:
        logger.info(f"Starting manual penalty application task (user: {user.email if user else 'system'})")

        # Log the manual execution
        log_activity(
            action='manual_penalty_execution_async',
            description=f'Manual penalty processing executed via Django background tasks (user: {user.email if user else "system"})',
            user=user,
            metadata={
                'user_id': user_id,
                'loan_ids': loan_ids,
                'processing_date': str(processing_date) if processing_date else None,
                'apply_penalties': apply_penalties,
                'trigger_rescheduling': trigger_rescheduling,
                'max_penalty_days': max_penalty_days,
                'grace_period_days': grace_period_days,
                'force_processing': force_processing,
                'task_audit_id': task_audit.id
            }
        )

        # Execute penalty processing with parameters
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

        # Update task audit with results
        execution_time = int((time.time() - start_time) * 1000)
        task_audit.mark_completed(
            result_summary={
                'penalties_applied': penalties_count,
                'reschedulings_triggered': reschedulings_count,
                'success_rate': success_rate,
                'total_loans_checked': analysis['total_loans_checked'],
                'processing_errors_count': len(processing_errors),
                'penalties_list': result['penalties_applied'][:10],
                'reschedulings_list': result['reschedulings_triggered'][:10]
            },
            execution_time_ms=execution_time
        )

        # Log results
        log_activity(
            action='manual_penalty_completed_async',
            description=f'Manual penalty run completed: {penalties_count} penalties, {reschedulings_count} reschedulings, {success_rate:.1f}% success',
            user=user,
            metadata={
                'user_id': user_id,
                'penalties_applied': penalties_count,
                'reschedulings_triggered': reschedulings_count,
                'success_rate': success_rate,
                'processing_errors': len(processing_errors),
                'process_id': result.get('process_id'),
                'total_loans_checked': analysis['total_loans_checked'],
                'task_audit_id': task_audit.id
            }
        )

        logger.info(f"Manual penalty application task completed: {penalties_count} penalties, {reschedulings_count} reschedulings")

        return {
            'success': True,
            'penalties_applied': penalties_count,
            'reschedulings_triggered': reschedulings_count,
            'success_rate': success_rate,
            'total_loans_checked': analysis['total_loans_checked'],
            'penalties_list': result['penalties_applied'][:10],
            'reschedulings_list': result['reschedulings_triggered'][:10],
            'errors_list': [{'loan_id': e['loan_id'], 'error': e['error']} for e in processing_errors[:5]]
        }

    except Exception as exc:
        execution_time = int((time.time() - start_time) * 1000)
        task_audit.mark_failed(
            error_details=str(exc),
            execution_time_ms=execution_time
        )
        
        logger.error(f"Manual penalty application task failed: {str(exc)}")

        # Log the failure
        log_activity(
            action='manual_penalty_error_async',
            description=f'Manual penalty processing failed: {str(exc)}',
            metadata={
                'user_id': user_id,
                'error': str(exc),
                'error_type': type(exc).__name__,
                'task_audit_id': task_audit.id
            }
        )

        raise exc