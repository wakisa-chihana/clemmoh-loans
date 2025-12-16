from django.core.management.base import BaseCommand, CommandError
from loans.tasks import apply_manual_penalties_task
from logs.utils import log_activity


class Command(BaseCommand):
    help = 'Apply daily penalties to overdue loans (triggers Celery task)'

    def add_arguments(self, parser):
        parser.add_argument(
            '--verbose',
            action='store_true',
            help='Show detailed analysis of all loans checked',
        )
        parser.add_argument(
            '--sync',
            action='store_true',
            help='Run synchronously instead of using Celery',
        )

    def handle(self, *args, **options):
        try:
            self.stdout.write('Applying daily penalties...')

            if options['sync']:
                # Run synchronously (for testing or when Celery is not available)
                from loans.services.penalty_rescheduling_service import PenaltyReschedulingService
                result = PenaltyReschedulingService.apply_daily_penalties()
                self._process_result(result, options)
            else:
                # Run via Celery task
                task = apply_manual_penalties_task.delay()
                self.stdout.write(f'Penalty application task queued with ID: {task.id}')

                # Wait for result (optional - for immediate feedback)
                try:
                    result = task.get(timeout=300)  # 5 minute timeout
                    self._process_result(result, options)
                except Exception as e:
                    self.stdout.write(
                        self.style.WARNING(f'Task queued successfully but result retrieval failed: {str(e)}')
                    )
                    self.stdout.write('Check Celery worker logs for task completion status.')

        except Exception as e:
            self.stderr.write(
                self.style.ERROR(f'Critical error during penalty application: {str(e)}')
            )
            log_activity(
                action='penalty_command_error',
                description=f'Penalty command failed: {str(e)}',
                metadata={
                    'command': 'apply_penalties',
                    'error': str(e),
                    'error_type': type(e).__name__
                }
            )
            raise CommandError(f'Penalty application failed: {str(e)}')

    def _process_result(self, result, options):
        """Process and display the penalty application result."""
        penalties_count = result.get('penalties_applied', 0)
        reschedulings_count = result.get('reschedulings_triggered', 0)
        success_rate = result.get('success_rate', 100)
        total_loans = result.get('total_loans_checked', 0)

        # Log the command execution
        log_activity(
            action='penalty_command_executed',
            description=f'Penalty command executed: {penalties_count} penalties, {reschedulings_count} reschedulings, {success_rate:.1f}% success',
            metadata={
                'command': 'apply_penalties',
                'penalties_applied': penalties_count,
                'reschedulings_triggered': reschedulings_count,
                'success_rate': success_rate,
                'total_loans_checked': total_loans
            }
        )

        # Display results
        if success_rate < 100:
            self.stdout.write(
                self.style.WARNING(
                    f'Process completed with {success_rate:.1f}% success rate.'
                )
            )
        else:
            self.stdout.write(
                self.style.SUCCESS(
                    f'Successfully applied penalties to {penalties_count} loans '
                    f'and triggered rescheduling for {reschedulings_count} loans.'
                )
            )

        self.stdout.write(f'Total loans checked: {total_loans}')
        self.stdout.write(f'Success rate: {success_rate:.1f}%')

        if options['verbose']:
            penalties_list = result.get('penalties_list', [])
            reschedulings_list = result.get('reschedulings_list', [])
            errors_list = result.get('errors_list', [])

            if penalties_list:
                self.stdout.write('\nPenalties applied:')
                for loan_id, amount in penalties_list:
                    self.stdout.write(f'  Loan {loan_id}: MWK {amount}')

            if reschedulings_list:
                self.stdout.write('\nReschedulings triggered:')
                for loan_id in reschedulings_list:
                    self.stdout.write(f'  Loan {loan_id}')

            if errors_list:
                self.stdout.write(f'\nProcessing errors:')
                for error in errors_list:
                    self.stdout.write(f'  Loan {error["loan_id"]}: {error["error"]}')
        else:
            self.stdout.write('\nUse --verbose to see detailed results')
