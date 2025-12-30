from background_task import background
from django.utils import timezone
from loans.services.penalty_rescheduling_service import PenaltyReschedulingService
from logs.utils import log_activity, log_background_task
import logging
import time

logger = logging.getLogger(__name__)


@background
def apply_daily_penalties_task():
    """
    Django background task to apply daily penalties to overdue loans.
    Runs automatically via scheduler.
    """
    start_time = time.time()
    
    # Create background task audit entry
    task_audit = log_background_task(
        task_name='apply_daily_penalties_task',
        status='running'
    )
    
    try:
        logger.info("Starting scheduled penalty application task")

        # Log the automated execution
        log_activity(
            action='automated_penalty_execution',
            description='Automated penalty processing executed via Django background tasks',
            metadata={
                'scheduler': 'django_background',
                'timestamp': timezone.now().isoformat(),
                'task_audit_id': task_audit.id
            }
        )

        # Execute penalty processing
        result = PenaltyReschedulingService.apply_daily_penalties()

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