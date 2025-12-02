"""
Management command to force complete payments in development mode
Usage: python manage.py force_complete_payment --tx-ref TX_REF
"""

from django.core.management.base import BaseCommand
from django.utils import timezone
from django.db import transaction
from django.db.models import Sum
from payments.models import PaymentWebhook, Payment
from loans.models import Loan
from decimal import Decimal
import logging

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Force complete a payment and update loan balance (Development/Testing)'

    def add_arguments(self, parser):
        parser.add_argument(
            '--tx-ref',
            type=str,
            required=True,
            help='Transaction reference to force complete',
        )
        parser.add_argument(
            '--skip-confirm',
            action='store_true',
            help='Skip confirmation prompt',
        )

    def handle(self, *args, **options):
        tx_ref = options['tx_ref']
        skip_confirm = options.get('skip_confirm', False)

        self.stdout.write(self.style.WARNING(f'\n{"="*70}'))
        self.stdout.write(self.style.WARNING('FORCE COMPLETE PAYMENT - DEVELOPMENT MODE'))
        self.stdout.write(self.style.WARNING(f'{"="*70}\n'))

        # Get webhook
        try:
            webhook = PaymentWebhook.objects.get(tx_ref=tx_ref)
        except PaymentWebhook.DoesNotExist:
            self.stdout.write(self.style.ERROR(f'❌ Webhook not found: {tx_ref}'))
            return

        # Get payment
        try:
            payment = Payment.objects.get(tx_ref=tx_ref)
        except Payment.DoesNotExist:
            self.stdout.write(self.style.ERROR(f'❌ Payment not found: {tx_ref}'))
            return

        # Get loan
        loan = webhook.loan
        if not loan:
            self.stdout.write(self.style.ERROR(f'❌ Loan not found'))
            return

        # Show current status
        self.stdout.write(self.style.NOTICE('Current Status:'))
        self.stdout.write(f'  Webhook Status: {webhook.verification_status}')
        self.stdout.write(f'  Payment Status: {payment.status}')
        self.stdout.write(f'  Amount: MWK {webhook.amount:,.2f}')
        self.stdout.write(f'  Loan #{loan.id}:')
        self.stdout.write(f'    Status: {loan.status}')
        self.stdout.write(f'    Amount Paid: MWK {loan.amount_paid:,.2f}')
        self.stdout.write(f'    Remaining: MWK {loan.remaining_balance:,.2f}')
        self.stdout.write('')

        # Confirm
        if not skip_confirm:
            response = input('⚠️  Force complete this payment? (yes/no): ')
            if response.lower() != 'yes':
                self.stdout.write(self.style.WARNING('Cancelled.'))
                return

        # Process
        try:
            with transaction.atomic():
                # Update payment
                payment.status = 'completed'
                payment.verification_status = 'verified'
                payment.verification_data = {
                    'status': 'successful',
                    'tx_ref': tx_ref,
                    'amount': float(webhook.amount),
                    'source': 'management_command_force_complete',
                    'completed_at': timezone.now().isoformat()
                }
                payment.save()

                # Update webhook
                webhook.processed = True
                webhook.is_verified = True
                webhook.verification_status = 'verified'
                webhook.verified_at = timezone.now()
                webhook.status = 'successful'
                webhook.event_type = 'payment.completed'
                webhook.completed_at = timezone.now()
                webhook.save()

                # Update loan balance
                total_paid = Payment.objects.filter(
                    loan=loan,
                    status='completed'
                ).aggregate(total=Sum('amount'))['total'] or Decimal('0')

                old_amount_paid = loan.amount_paid
                old_balance = loan.remaining_balance

                loan.amount_paid = total_paid
                total_to_repay = loan.total_amount_to_repay or loan.amount
                loan.remaining_balance = max(Decimal('0'), total_to_repay - total_paid)

                if loan.remaining_balance <= Decimal('0'):
                    loan.status = 'paid'
                    loan.closed_at = timezone.now()
                    loan.payment_status = 'completed'
                elif loan.amount_paid > Decimal('0'):
                    if loan.status in ['approved', 'pending', 'disbursed']:
                        loan.status = 'active'
                    loan.payment_status = 'partial'

                if not loan.payment_transaction_id:
                    loan.payment_transaction_id = tx_ref

                loan.save()

                # Success message
                self.stdout.write('')
                self.stdout.write(self.style.SUCCESS(f'{"="*70}'))
                self.stdout.write(self.style.SUCCESS('✅ PAYMENT COMPLETED SUCCESSFULLY'))
                self.stdout.write(self.style.SUCCESS(f'{"="*70}'))
                self.stdout.write('')
                self.stdout.write(self.style.SUCCESS('Updated Status:'))
                self.stdout.write(f'  Payment: {payment.status} ({payment.verification_status})')
                self.stdout.write(f'  Webhook: {webhook.verification_status}')
                self.stdout.write(f'  Loan #{loan.id}:')
                self.stdout.write(f'    Status: {loan.status}')
                self.stdout.write(f'    Amount Paid: MWK {old_amount_paid:,.2f} → MWK {loan.amount_paid:,.2f}')
                self.stdout.write(f'    Remaining: MWK {old_balance:,.2f} → MWK {loan.remaining_balance:,.2f}')
                self.stdout.write(f'    Payment Status: {loan.payment_status}')
                self.stdout.write('')

                if loan.status == 'paid':
                    self.stdout.write(self.style.SUCCESS('🎉 LOAN FULLY PAID!'))
                elif loan.payment_status == 'partial':
                    paid_pct = (loan.amount_paid / total_to_repay * 100) if total_to_repay > 0 else 0
                    self.stdout.write(self.style.SUCCESS(f'💰 Loan {paid_pct:.1f}% paid'))

        except Exception as e:
            self.stdout.write(self.style.ERROR(f'\n❌ ERROR: {str(e)}'))
            import traceback
            self.stdout.write(self.style.ERROR(traceback.format_exc()))
            raise
