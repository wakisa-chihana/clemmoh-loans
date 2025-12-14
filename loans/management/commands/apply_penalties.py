from django.core.management.base import BaseCommand, CommandError
from loans.services.penalty_rescheduling_service import PenaltyReschedulingService
from logs.utils import log_activity


class Command(BaseCommand):
    help = 'Apply daily penalties to overdue loans'

    def add_arguments(self, parser):
        parser.add_argument(
            '--verbose',
            action='store_true',
            help='Show detailed analysis of all loans checked',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Run without making any changes (validation only)',
        )

    def handle(self, *args, **options):
        try:
            if options['dry_run']:
                self.stdout.write('Running in DRY-RUN mode - no changes will be made')
            
            self.stdout.write('Applying daily penalties...')
            
            # Run the penalty application
            result = PenaltyReschedulingService.apply_daily_penalties()
            
            penalties_count = len(result['penalties_applied'])
            reschedulings_count = len(result['reschedulings_triggered'])
            analysis = result['analysis']
            success_rate = result.get('success_rate', 100)
            processing_errors = result.get('processing_errors', [])
            
            # Log the command execution
            log_activity(
                action='penalty_command_executed',
                description=f'Penalty command executed: {penalties_count} penalties, {reschedulings_count} reschedulings, {success_rate:.1f}% success',
                metadata={
                    'command': 'apply_penalties',
                    'dry_run': options['dry_run'],
                    'verbose': options['verbose'],
                    'penalties_applied': penalties_count,
                    'reschedulings_triggered': reschedulings_count,
                    'success_rate': success_rate,
                    'processing_errors': len(processing_errors),
                    'process_id': result.get('process_id')
                }
            )
            
            # Display results
            if success_rate < 100:
                self.stdout.write(
                    self.style.WARNING(
                        f'Process completed with {success_rate:.1f}% success rate. '
                        f'{len(processing_errors)} loans had processing errors.'
                    )
                )
            else:
                self.stdout.write(
                    self.style.SUCCESS(
                        f'Successfully applied penalties to {penalties_count} loans '
                        f'and triggered rescheduling for {reschedulings_count} loans.'
                    )
                )
            
            self.stdout.write(f'Total loans checked: {analysis["total_loans_checked"]}')
            self.stdout.write(f'Success rate: {success_rate:.1f}%')
            
            if options['verbose']:
                if penalties_count > 0:
                    self.stdout.write('\nPenalties applied:')
                    for loan_id, amount in result['penalties_applied']:
                        self.stdout.write(f'  Loan {loan_id}: MWK {amount}')
                
                if reschedulings_count > 0:
                    self.stdout.write('\nReschedulings triggered:')
                    for loan_id in result['reschedulings_triggered']:
                        self.stdout.write(f'  Loan {loan_id}')
                
                skipped_count = len(analysis['loans_skipped'])
                if skipped_count > 0:
                    self.stdout.write(f'\nLoans skipped ({skipped_count}):')
                    for skip_info in analysis['loans_skipped'][:10]:  # Show first 10
                        self.stdout.write(f'  Loan {skip_info["loan_id"]}: {skip_info["reason"]}')
                    if skipped_count > 10:
                        self.stdout.write(f'  ... and {skipped_count - 10} more')
                
                if processing_errors:
                    self.stdout.write(f'\nProcessing errors ({len(processing_errors)}):')
                    for error in processing_errors[:5]:  # Show first 5
                        self.stdout.write(f'  Loan {error["loan_id"]}: {error["error"]}')
                    if len(processing_errors) > 5:
                        self.stdout.write(f'  ... and {len(processing_errors) - 5} more')
            else:
                self.stdout.write(f'Loans with penalties: {len(analysis["loans_with_penalties"])}')
                self.stdout.write(f'Loans rescheduled: {len(analysis["loans_rescheduled"])}')
                self.stdout.write(f'Loans skipped: {len(analysis["loans_skipped"])}')
                self.stdout.write(f'Processing errors: {len(processing_errors)}')
                self.stdout.write('\nUse --verbose to see detailed analysis')
            
            # Exit with error code if there were critical issues
            if success_rate < 90:  # Less than 90% success
                raise CommandError(f'Penalty application completed with low success rate: {success_rate:.1f}%')
                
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
