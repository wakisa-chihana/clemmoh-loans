"""
Management command to manually verify pending payments.
Usage: python manage.py verify_payments [--tx-ref TX_REF] [--all] [--hours HOURS]
"""

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from payments.models import PaymentWebhook, Payment
from payments.services import paychangu_service
import logging

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Verify pending payments with PayChangu'

    def add_arguments(self, parser):
        parser.add_argument(
            '--tx-ref',
            type=str,
            help='Verify a specific transaction reference',
        )
        parser.add_argument(
            '--all',
            action='store_true',
            help='Verify all pending payments',
        )
        parser.add_argument(
            '--hours',
            type=int,
            default=24,
            help='Number of hours to look back for pending payments (default: 24)',
        )
        parser.add_argument(
            '--force',
            action='store_true',
            help='Force re-verification even if already verified',
        )

    def handle(self, *args, **options):
        tx_ref = options.get('tx_ref')
        verify_all = options.get('all')
        hours_back = options.get('hours')
        force = options.get('force')

        if tx_ref:
            # Verify specific transaction
            self.stdout.write(self.style.NOTICE(f'Verifying payment: {tx_ref}'))
            success, message = paychangu_service.verify_and_process_payment(
                tx_ref, 
                max_retries=5,
                force_reverify=force
            )
            
            if success:
                self.stdout.write(self.style.SUCCESS(f'✓ {message}'))
            else:
                self.stdout.write(self.style.ERROR(f'✗ {message}'))
        
        elif verify_all:
            # Verify all pending payments
            self.stdout.write(self.style.NOTICE(f'Running background verification for last {hours_back} hours...'))
            results = paychangu_service.background_verify_payments(hours_back)
            
            self.stdout.write(self.style.SUCCESS(f"\nVerification Results:"))
            self.stdout.write(f"  Total checked: {results['total_checked']}")
            self.stdout.write(f"  Verified: {results['verified']}")
            self.stdout.write(f"  Already verified: {results['already_verified']}")
            self.stdout.write(f"  Failed: {results['failed']}")
            
            if results['errors']:
                self.stdout.write(self.style.ERROR(f"\nErrors:"))
                for error in results['errors']:
                    self.stdout.write(f"  - {error}")
        
        else:
            # Show pending payments
            cutoff = timezone.now() - timezone.timedelta(hours=hours_back)
            pending = PaymentWebhook.objects.filter(
                created_at__gte=cutoff,
                processed=False
            ).order_by('-created_at')[:20]
            
            if not pending.exists():
                self.stdout.write(self.style.SUCCESS('No pending payments found'))
                return
            
            self.stdout.write(self.style.NOTICE(f'Found {pending.count()} pending payments:'))
            self.stdout.write('')
            
            for webhook in pending:
                status_color = self.style.WARNING
                if webhook.is_verified:
                    status_color = self.style.SUCCESS
                elif webhook.verification_attempts >= 5:
                    status_color = self.style.ERROR
                
                self.stdout.write(
                    f"  {webhook.tx_ref} - "
                    f"MWK {webhook.amount:,.2f} - "
                    f"{status_color(webhook.verification_status)} - "
                    f"Attempts: {webhook.verification_attempts}/5 - "
                    f"Loan: {webhook.loan_id or 'N/A'}"
                )
            
            self.stdout.write('')
            self.stdout.write(self.style.NOTICE('Use --all to verify all pending payments'))
            self.stdout.write(self.style.NOTICE('Use --tx-ref TX_REF to verify a specific payment'))
