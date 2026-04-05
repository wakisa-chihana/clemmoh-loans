"""
Health check and monitoring endpoints for Celery tasks.
Provides real-time status, metrics, and diagnostics.
"""

import logging
from datetime import timedelta
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_http_methods
from django.contrib.auth.decorators import login_required
from django.views.decorators.cache import cache_page

from loans.models import Loan, LoanPenalty
from logs.models import ActivityLog, BackgroundTasksAudit

logger = logging.getLogger(__name__)


@require_http_methods(["GET"])
@cache_page(60)  # Cache for 1 minute
def health_check_penalties(request):
    """
    Health check endpoint for penalty processing.
    Returns status, recent metrics, and any issues.
    
    Response:
    {
        "status": "healthy|warning|critical",
        "last_run": "2026-04-05T12:00:00Z",
        "penalties_24h": 150,
        "overdue_loans": 25,
        "pending_loans": 10,
        "issues": [],
        "message": "System healthy"
    }
    """
    try:
        now = timezone.now()
        twentyfour_hours_ago = now - timedelta(hours=24)
        
        # Get recent task execution
        recent_task = BackgroundTasksAudit.objects.filter(
            task_name='apply_daily_penalties_celery'
        ).order_by('-created_at').first()
        
        last_run = recent_task.created_at if recent_task else None
        last_run_status = recent_task.status if recent_task else 'unknown'
        
        # Count recent penalties
        recent_penalties = LoanPenalty.objects.filter(
            created_at__gte=twentyfour_hours_ago
        ).count()
        
        # Count overdue loans
        overdue_loans = Loan.objects.filter(status='overdue').count()
        
        # Count pending loans
        pending_loans = Loan.objects.filter(status='pending').count()
        
        # Determine health status
        issues = []
        
        # Check if task ran recently (within last 25 hours)
        if last_run:
            hours_since_last_run = (now - last_run).total_seconds() / 3600
            if hours_since_last_run > 25:
                issues.append(f"Last penalty run was {hours_since_last_run:.1f} hours ago")
        else:
            issues.append("No penalty task runs recorded")
        
        # Check for consistent failures
        recent_failures = BackgroundTasksAudit.objects.filter(
            task_name='apply_daily_penalties_celery',
            status='failed',
            created_at__gte=twentyfour_hours_ago
        ).count()
        
        if recent_failures >= 3:
            issues.append(f"Task failed {recent_failures} times in last 24 hours")
        
        # Check for unprocessed overdue loans
        old_overdue = Loan.objects.filter(
            status='overdue',
            due_date__lt=now - timedelta(days=30)
        ).count()
        
        if old_overdue > 0:
            issues.append(f"{old_overdue} loans overdue for >30 days")
        
        # Determine overall status
        if not issues:
            status = 'healthy'
            message = 'Penalty processing working normally'
        elif len(issues) == 1 and recent_failures < 3:
            status = 'warning'
            message = 'Minor issues detected, but processing continues'
        else:
            status = 'critical'
            message = 'Critical issues detected - investigate immediately'
        
        return JsonResponse({
            'status': status,
            'timestamp': now.isoformat(),
            'last_run': last_run.isoformat() if last_run else None,
            'last_run_status': last_run_status,
            'penalties_last_24h': recent_penalties,
            'overdue_loans_active': overdue_loans,
            'pending_loans': pending_loans,
            'recent_failures_24h': recent_failures,
            'issues': issues,
            'message': message,
        })
        
    except Exception as e:
        logger.error(f"Health check error: {str(e)}")
        return JsonResponse({
            'status': 'error',
            'error': str(e),
            'message': 'Failed to perform health check'
        }, status=500)


@require_http_methods(["GET"])
@login_required
def penalty_metrics(request):
    """
    Detailed metrics for penalty processing.
    Requires authentication.
    
    Response:
    {
        "summary": {...},
        "recent_tasks": [...],
        "performance": {...},
        "trends": {...}
    }
    """
    try:
        now = timezone.now()
        day_ago = now - timedelta(days=1)
        week_ago = now - timedelta(days=7)
        
        # Task execution metrics
        daily_tasks = BackgroundTasksAudit.objects.filter(
            task_name='apply_daily_penalties_celery',
            created_at__gte=day_ago
        )
        
        weekly_tasks = BackgroundTasksAudit.objects.filter(
            task_name='apply_daily_penalties_celery',
            created_at__gte=week_ago
        )
        
        # Calculate metrics
        daily_count = daily_tasks.count()
        daily_success = daily_tasks.filter(status='completed').count()
        daily_failed = daily_tasks.filter(status='failed').count()
        
        weekly_count = weekly_tasks.count()
        weekly_success = weekly_tasks.filter(status='completed').count()
        weekly_failed = weekly_tasks.filter(status='failed').count()
        
        # Penalty metrics
        daily_penalties = LoanPenalty.objects.filter(
            created_at__gte=day_ago
        ).count()
        
        total_penalty_value = LoanPenalty.objects.filter(
            created_at__gte=week_ago
        ).aggregate(total=__import__('django.db.models', fromlist=['Sum']).Sum('penalty_amount'))
        
        # Loan status breakdown
        loans_by_status = {
            'pending': Loan.objects.filter(status='pending').count(),
            'approved': Loan.objects.filter(status='approved').count(),
            'active': Loan.objects.filter(status='active').count(),
            'overdue': Loan.objects.filter(status='overdue').count(),
            'paid': Loan.objects.filter(status='paid').count(),
            'defaulted': Loan.objects.filter(status='defaulted').count(),
        }
        
        # Average execution time
        completed_tasks = daily_tasks.filter(status='completed')
        avg_exec_time = 0
        if completed_tasks.exists():
            total_time = sum(t.result_summary.get('execution_time_ms', 0) 
                           for t in completed_tasks if t.result_summary)
            avg_exec_time = total_time // max(completed_tasks.count(), 1)
        
        return JsonResponse({
            'timestamp': now.isoformat(),
            'summary': {
                'daily_task_runs': daily_count,
                'daily_successful': daily_success,
                'daily_failed': daily_failed,
                'daily_success_rate': (daily_success / daily_count * 100) if daily_count > 0 else 0,
                'daily_penalties_applied': daily_penalties,
            },
            'weekly': {
                'total_runs': weekly_count,
                'successful': weekly_success,
                'failed': weekly_failed,
                'success_rate': (weekly_success / weekly_count * 100) if weekly_count > 0 else 0,
                'avg_execution_time_ms': avg_exec_time,
            },
            'loans': loans_by_status,
            'total_penalties_week': float(total_penalty_value['total'] or 0),
            'recent_tasks': [
                {
                    'id': t.id,
                    'created': t.created_at.isoformat(),
                    'status': t.status,
                    'error': t.error_message[:100] if t.error_message else None,
                }
                for t in daily_tasks.order_by('-created_at')[:10]
            ]
        })
        
    except Exception as e:
        logger.error(f"Metrics error: {str(e)}")
        return JsonResponse({
            'error': str(e),
            'message': 'Failed to generate metrics'
        }, status=500)


@require_http_methods(["GET"])
def celery_worker_status(request):
    """
    Check Celery worker and broker status.
    Returns connectivity and task queue status.
    """
    try:
        from celery import current_app
        from celery.exceptions import ConnectionError as CeleryConnectionError
        
        # Check if Celery app is ready
        try:
            current_app.control.inspect().active()
            celery_status = 'connected'
            celery_message = 'Celery broker is reachable'
        except (CeleryConnectionError, Exception) as e:
            celery_status = 'disconnected'
            celery_message = f'Celery broker unreachable: {str(e)[:100]}'
        
        # Get worker info
        try:
            inspector = current_app.control.inspect()
            active_workers = inspector.active()
            worker_count = len(active_workers) if active_workers else 0
        except:
            worker_count = 0
        
        return JsonResponse({
            'timestamp': timezone.now().isoformat(),
            'celery_status': celery_status,
            'celery_message': celery_message,
            'active_workers': worker_count,
            'broker_url': current_app.conf.broker_url,
        })
        
    except Exception as e:
        logger.error(f"Worker status error: {str(e)}")
        return JsonResponse({
            'status': 'error',
            'error': str(e)
        }, status=500)
