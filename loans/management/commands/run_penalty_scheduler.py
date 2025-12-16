from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from loans.tasks import apply_daily_penalties_task
from logs.utils import log_activity
import time
import datetime


class Command(BaseCommand):
    help = 'DEPRECATED: Run penalty scheduler (use Celery Beat instead). This command is kept for backward compatibility.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Run in dry-run mode (no actual changes)',
        )
        parser.add_argument(
            '--once',
            action='store_true',
            help='Run penalty application once and exit (for testing)',
        )

    def handle(self, *args, **options):
        self.stdout.write(
            self.style.WARNING(
                '⚠️  DEPRECATED: This scheduler is deprecated. Use Celery Beat instead:\n'
                '   celery -A clemmoh_loans beat --loglevel=info\n'
                '   celery -A clemmoh_loans worker --loglevel=info'
            )
        )

        if options['once']:
            self.stdout.write('Running penalty application once (via Celery task)...')
            self.run_penalty_application(options['dry_run'])
            return

        # Continuous scheduling loop (deprecated)
        self.stdout.write(
            self.style.WARNING(
                'Starting DEPRECATED penalty scheduling... Use Celery Beat instead!'
            )
        )
        self.stdout.write('Schedule: Every 5 hours + Daily at 1:00 PM')

        try:
            while True:
                now = timezone.now()

                # Check if it's time to run penalties
                if self.should_run_penalties(now):
                    self.stdout.write(f'[{now.strftime("%Y-%m-%d %H:%M:%S")}] Running scheduled penalty application...')
                    self.run_penalty_application(options['dry_run'])
                    self.stdout.write(f'[{now.strftime("%Y-%m-%d %H:%M:%S")}] Penalty application completed.')
                else:
                    next_run = self.get_next_run_time(now)
                    wait_seconds = (next_run - now).total_seconds()
                    self.stdout.write(f'[{now.strftime("%Y-%m-%d %H:%M:%S")}] Next run at {next_run.strftime("%Y-%m-%d %H:%M:%S")} (in {wait_seconds:.0f} seconds)')

                    # Wait until next run time (with 60-second checks to allow for graceful shutdown)
                    while wait_seconds > 0:
                        time.sleep(min(60, wait_seconds))
                        wait_seconds -= 60

                        # Check for keyboard interrupt
                        try:
                            # Non-blocking check for interrupt
                            pass
                        except KeyboardInterrupt:
                            raise

        except KeyboardInterrupt:
            self.stdout.write(
                self.style.WARNING('\nReceived interrupt signal. Shutting down gracefully...')
            )
        except Exception as e:
            self.stderr.write(
                self.style.ERROR(f'Critical error in penalty scheduler: {str(e)}')
            )
            log_activity(
                action='penalty_scheduler_error',
                description=f'Penalty scheduler failed: {str(e)}',
                metadata={
                    'error': str(e),
                    'error_type': type(e).__name__
                }
            )
            raise CommandError(f'Penalty scheduler failed: {str(e)}')

    def should_run_penalties(self, now):
        """
        Check if penalties should run at the current time.
        Runs every 5 hours and daily at 1:00 PM.
        """
        current_hour = now.hour
        current_minute = now.minute

        # Daily run at 1:00 PM (13:00)
        if current_hour == 13 and current_minute == 0:
            return True

        # Every 5 hours: 00:00, 05:00, 10:00, 15:00, 20:00
        if current_hour % 5 == 0 and current_minute == 0:
            return True

        return False

    def get_next_run_time(self, now):
        """
        Calculate the next time penalties should run.
        """
        # Start with current time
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

        return next_time

    def run_penalty_application(self, dry_run=False):
        """
        Execute the penalty application process via Celery.
        """
        try:
            # Log scheduler execution
            log_activity(
                action='penalty_scheduler_run',
                description=f'Deprecated scheduler executed penalty task (dry_run={dry_run})',
                metadata={
                    'scheduler': 'deprecated_django_scheduler',
                    'dry_run': dry_run,
                    'timestamp': timezone.now().isoformat()
                }
            )

            if dry_run:
                # For dry-run, run synchronously
                from loans.services.penalty_rescheduling_service import PenaltyReschedulingService
                result = PenaltyReschedulingService.apply_daily_penalties()
                penalties_count = len(result['penalties_applied'])
                reschedulings_count = len(result['reschedulings_triggered'])
                success_rate = result.get('success_rate', 100)
            else:
                # Run via Celery task
                task = apply_daily_penalties_task.delay()
                self.stdout.write(f'  Task queued with ID: {task.id}')

                # Wait for result
                try:
                    result = task.get(timeout=300)  # 5 minute timeout
                    penalties_count = result.get('penalties_applied', 0)
                    reschedulings_count = result.get('reschedulings_triggered', 0)
                    success_rate = result.get('success_rate', 100)
                except Exception as e:
                    self.stdout.write(f'  Task execution failed: {str(e)}')
                    return

            # Log results
            log_activity(
                action='penalty_scheduler_completed',
                description=f'Deprecated scheduler penalty run completed: {penalties_count} penalties, {reschedulings_count} reschedulings, {success_rate:.1f}% success',
                metadata={
                    'scheduler': 'deprecated_django_scheduler',
                    'dry_run': dry_run,
                    'penalties_applied': penalties_count,
                    'reschedulings_triggered': reschedulings_count,
                    'success_rate': success_rate
                }
            )

            # Output results
            if success_rate < 100:
                self.stdout.write(
                    self.style.WARNING(
                        f'  Process completed with {success_rate:.1f}% success rate.'
                    )
                )
            else:
                self.stdout.write(
                    self.style.SUCCESS(
                        f'  Successfully applied penalties to {penalties_count} loans '
                        f'and triggered rescheduling for {reschedulings_count} loans.'
                    )
                )

        except Exception as e:
            self.stderr.write(
                self.style.ERROR(f'Error during penalty application: {str(e)}')
            )
            log_activity(
                action='penalty_scheduler_error',
                description=f'Penalty application failed: {str(e)}',
                metadata={
                    'scheduler': 'deprecated_django_scheduler',
                    'dry_run': dry_run,
                    'error': str(e),
                    'error_type': type(e).__name__
                }
            )
            raise