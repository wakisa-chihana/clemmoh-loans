"""
Quick fix command to manually verify and clear payment balances.
Usage: python manage.py quick_balance_fix [--all] [--loan LOAN_ID] [--verify-pending]
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from payments.models import Payment, PaymentWebhook
from loans.models import Loan
from payments.services import paychangu_service
from decimal import Decimal
import logging

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Quickly fix stuck payments by clearing uncleared balances'

    def add_arguments(self, parser):
        parser.add_argument(
            '--all',
            action='store_true',
            help='Fix all pending/uncleared payments',
        )
        parser.add_argument(
            '--loan',
            type=int,
            help='Fix a specific loan ID',
        )
        parser.add_argument(
            '--verify-pending',
            action='store_true',
            help='Verify all pending payments with PayChangu',
        )

    def handle(self, *args, **options):
        all_payments = options.get('all')
        loan_id = options.get('loan')
        verify_pending = options.get('verify_pending')

        if loan_id:
            self.stdout.write(self.style.NOTICE(f'Fixing payment for Loan #{loan_id}...'))
            self.fix_loan_payment(loan_id)
        elif verify_pending:
            self.stdout.write(self.style.NOTICE('Verifying all pending payments...'))
            self.verify_all_pending()
        elif all_payments:
            self.stdout.write(self.style.NOTICE('Fixing ALL uncleared payments...'))
            self.fix_all_payments()
        else:
            self.stdout.write(self.style.WARNING('Please specify --all, --loan, or --verify-pending'))

    def fix_loan_payment(self, loan_id):
        """Fix payment for a specific loan."""
        try:
            loan = Loan.objects.get(id=loan_id)
        except Loan.DoesNotExist:
            self.stdout.write(self.style.ERROR(f'❌ Loan #{loan_id} not found'))
            return

        # Get all completed payments for this loan
        payments = Payment.objects.filter(loan=loan, status='completed')
        total_paid = sum(p.amount for p in payments)

        self.stdout.write(f'\nLoan {loan_id}:')
        self.stdout.write(f'  Total Amount: MWK {loan.amount:,.2f}')
        self.stdout.write(f'  Current Paid: MWK {loan.amount_paid:,.2f}')
        self.stdout.write(f'  Sum of Completed Payments: MWK {total_paid:,.2f}')
        self.stdout.write(f'  Remaining Balance: MWK {loan.remaining_balance:,.2f}')

        # If sum doesn't match, update it
        if loan.amount_paid != total_paid:
            self.stdout.write(self.style.WARNING(
                f'⚠️  Balance mismatch detected! Fixing: {loan.amount_paid:,.2f} → {total_paid:,.2f}'
            ))
            
            with transaction.atomic():
                loan.amount_paid = total_paid
                total_to_repay = loan.total_amount_to_repay or loan.amount
                loan.remaining_balance = max(Decimal('0'), total_to_repay - total_paid)

                if loan.remaining_balance <= Decimal('0'):
                    loan.status = 'paid'
                    loan.payment_status = 'completed'
                    loan.closed_at = timezone.now()
                    self.stdout.write(self.style.SUCCESS(f'✅ Loan marked as PAID'))
                else:
                    if loan.status == 'approved':
                        loan.status = 'active'
                    loan.payment_status = 'partial'
                    self.stdout.write(self.style.SUCCESS(f'✅ Loan marked as ACTIVE (partially paid)'))

                loan.save()
                self.stdout.write(self.style.SUCCESS(
                    f'✅ Balance updated: MWK {loan.remaining_balance:,.2f}'
                ))
        else:
            self.stdout.write(self.style.SUCCESS('✅ Balance is correct, no fix needed'))

    def fix_all_payments(self):
        """Fix all loans with payment amount mismatches."""
        loans = Loan.objects.filter(status__in=['active', 'approved', 'disbursed']).exclude(status='paid')
        count_fixed = 0

        for loan in loans:
            payments = Payment.objects.filter(loan=loan, status='completed')
            total_paid = sum(p.amount for p in payments)

            if loan.amount_paid != total_paid:
                self.stdout.write(f'\n🔧 Fixing Loan {loan.pk}...')
                with transaction.atomic():
                    loan.amount_paid = total_paid
                    total_to_repay = loan.total_amount_to_repay or loan.amount
                    loan.remaining_balance = max(Decimal('0'), total_to_repay - total_paid)

                    if loan.remaining_balance <= Decimal('0'):
                        loan.status = 'paid'
                        loan.payment_status = 'completed'
                        loan.closed_at = timezone.now()
                    else:
                        if loan.status == 'approved':
                            loan.status = 'active'
                        loan.payment_status = 'partial'

                    loan.save()
                    count_fixed += 1
                    self.stdout.write(self.style.SUCCESS(
                        f'  ✅ Updated: {loan.amount_paid:,.2f} / {total_to_repay:,.2f}'
                    ))

        self.stdout.write('\n' + '='*70)
        self.stdout.write(self.style.SUCCESS(f'✅ FIXED {count_fixed} loans with balance mismatches'))
        self.stdout.write('='*70)

    def verify_all_pending(self):
        """Verify all pending payments with PayChangu API."""
        # Find all unverified webhooks
        webhooks = PaymentWebhook.objects.filter(
            verification_status__in=['pending', 'verifying']
        ).order_by('created_at')

        self.stdout.write(f'\nFound {webhooks.count()} pending webhooks\n')

        verified_count = 0
        for webhook in webhooks:
            self.stdout.write(f'Verifying {webhook.tx_ref}...', ending=' ')
            try:
                success, message = paychangu_service.verify_and_process_payment(
                    webhook.tx_ref,
                    force_reverify=True,
                    force_complete=True
                )
                if success:
                    self.stdout.write(self.style.SUCCESS('✅ VERIFIED'))
                    verified_count += 1
                else:
                    self.stdout.write(self.style.WARNING(f'⚠️  {message}'))
            except Exception as e:
                self.stdout.write(self.style.ERROR(f'❌ {str(e)}'))

        self.stdout.write('\n' + '='*70)
        self.stdout.write(self.style.SUCCESS(f'✅ VERIFIED {verified_count} payments'))
        self.stdout.write('='*70)
