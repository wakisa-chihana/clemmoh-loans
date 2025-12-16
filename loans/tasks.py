from celery import shared_task
from django.utils import timezone
from loans.services.penalty_rescheduling_service import PenaltyReschedulingService
from logs.utils import log_activity
import logging

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=3)
def apply_daily_penalties_task(self):
    """
    Celery task to apply daily penalties to overdue loans.
    Runs automatically via Celery Beat schedule.
    """
    try:
        logger.info("Starting scheduled penalty application task")

        # Log the automated execution
        log_activity(
            action='automated_penalty_execution',
            description='Automated penalty processing executed via Celery Beat',
            metadata={
                'scheduler': 'celery_beat',
                'task_id': self.request.id,
                'timestamp': timezone.now().isoformat()
            }
        )

        # Execute penalty processing
        result = PenaltyReschedulingService.apply_daily_penalties()

        penalties_count = len(result['penalties_applied'])
        reschedulings_count = len(result['reschedulings_triggered'])
        analysis = result['analysis']
        success_rate = result.get('success_rate', 100)
        processing_errors = result.get('processing_errors', [])

        # Log results
        log_activity(
            action='automated_penalty_completed',
            description=f'Automated penalty run completed: {penalties_count} penalties, {reschedulings_count} reschedulings, {success_rate:.1f}% success',
            metadata={
                'scheduler': 'celery_beat',
                'task_id': self.request.id,
                'penalties_applied': penalties_count,
                'reschedulings_triggered': reschedulings_count,
                'success_rate': success_rate,
                'processing_errors': len(processing_errors),
                'process_id': result.get('process_id'),
                'total_loans_checked': analysis['total_loans_checked']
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
        logger.error(f"Penalty application task failed: {str(exc)}")

        # Log the failure
        log_activity(
            action='automated_penalty_error',
            description=f'Automated penalty processing failed: {str(exc)}',
            metadata={
                'scheduler': 'celery_beat',
                'task_id': self.request.id,
                'error': str(exc),
                'error_type': type(exc).__name__,
                'retry_count': self.request.retries
            }
        )

        # Retry with exponential backoff
        if self.request.retries < self.max_retries:
            countdown = 60 * (2 ** self.request.retries)  # 1min, 2min, 4min
            logger.info(f"Retrying penalty task in {countdown} seconds (attempt {self.request.retries + 1}/{self.max_retries + 1})")
            raise self.retry(countdown=countdown, exc=exc)

        # Max retries exceeded
        raise exc


@shared_task(bind=True)
def apply_manual_penalties_task(self, loan_ids=None, processing_date=None, apply_penalties=True,
                               trigger_rescheduling=True, max_penalty_days=None,
                               grace_period_days=None, force_processing=False, user_id=None):
    """
    Celery task to apply penalties manually with custom parameters.
    Can be called from web interface or API.
    """
    try:
        from django.contrib.auth import get_user_model
        User = get_user_model()

        user = None
        if user_id:
            try:
                user = User.objects.get(id=user_id)
            except User.DoesNotExist:
                pass

        logger.info(f"Starting manual penalty application task (user: {user.email if user else 'system'})")

        # Log the manual execution
        log_activity(
            action='manual_penalty_execution_async',
            description=f'Manual penalty processing executed via Celery (user: {user.email if user else "system"})',
            user=user,
            metadata={
                'task_id': self.request.id,
                'user_id': user_id,
                'loan_ids': loan_ids,
                'processing_date': str(processing_date) if processing_date else None,
                'apply_penalties': apply_penalties,
                'trigger_rescheduling': trigger_rescheduling,
                'max_penalty_days': max_penalty_days,
                'grace_period_days': grace_period_days,
                'force_processing': force_processing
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

        # Log results
        log_activity(
            action='manual_penalty_completed_async',
            description=f'Manual penalty run completed: {penalties_count} penalties, {reschedulings_count} reschedulings, {success_rate:.1f}% success',
            user=user,
            metadata={
                'task_id': self.request.id,
                'user_id': user_id,
                'penalties_applied': penalties_count,
                'reschedulings_triggered': reschedulings_count,
                'success_rate': success_rate,
                'processing_errors': len(processing_errors),
                'process_id': result.get('process_id'),
                'total_loans_checked': analysis['total_loans_checked']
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
        logger.error(f"Manual penalty application task failed: {str(exc)}")

        # Log the failure
        log_activity(
            action='manual_penalty_error_async',
            description=f'Manual penalty processing failed: {str(exc)}',
            metadata={
                'task_id': self.request.id,
                'user_id': user_id,
                'error': str(exc),
                'error_type': type(exc).__name__
            }
        )

        raise exc