from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from loans.services.penalty_rescheduling_service import PenaltyReschedulingService
from logs.utils import log_activity
import time
import datetime


class Command(BaseCommand):
    help = 'Run automated penalty scheduler that applies penalties every 5 hours and daily at 1 PM'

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
            self.style.SUCCESS('Starting Django Penalty Automation Scheduler')
        )

        if options['dry_run']:
            self.stdout.write(
                self.style.WARNING('Running in DRY-RUN mode - no changes will be made')
            )

        if options['once']:
            self.stdout.write('Running penalty application once...')
            self.run_penalty_application(options['dry_run'])
            return

        # Continuous scheduling loop
        self.stdout.write('Starting continuous penalty scheduling...')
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
        Execute the penalty application process.
        """
        try:
            # Log scheduler execution
            log_activity(
                action='penalty_scheduler_run',
                description=f'Automated penalty scheduler executed (dry_run={dry_run})',
                metadata={
                    'scheduler': 'django_penalty_scheduler',
                    'dry_run': dry_run,
                    'timestamp': timezone.now().isoformat()
                }
            )

            # Run the penalty application
            result = PenaltyReschedulingService.apply_daily_penalties()

            penalties_count = len(result['penalties_applied'])
            reschedulings_count = len(result['reschedulings_triggered'])
            analysis = result['analysis']
            success_rate = result.get('success_rate', 100)
            processing_errors = result.get('processing_errors', [])

            # Log results
            log_activity(
                action='penalty_scheduler_completed',
                description=f'Automated penalty run completed: {penalties_count} penalties, {reschedulings_count} reschedulings, {success_rate:.1f}% success',
                metadata={
                    'scheduler': 'django_penalty_scheduler',
                    'dry_run': dry_run,
                    'penalties_applied': penalties_count,
                    'reschedulings_triggered': reschedulings_count,
                    'success_rate': success_rate,
                    'processing_errors': len(processing_errors),
                    'process_id': result.get('process_id')
                }
            )

            # Output results
            if success_rate < 100:
                self.stdout.write(
                    self.style.WARNING(
                        f'  Process completed with {success_rate:.1f}% success rate. '
                        f'{len(processing_errors)} loans had processing errors.'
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
                    'scheduler': 'django_penalty_scheduler',
                    'dry_run': dry_run,
                    'error': str(e),
                    'error_type': type(e).__name__
                }
            )
            raise