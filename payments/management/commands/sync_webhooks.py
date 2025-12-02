"""
Management command to sync webhook status with payment status
Usage: python manage.py sync_webhooks [--tx-ref TX_REF] [--all]
"""

from django.core.management.base import BaseCommand
from payments.models import PaymentWebhook, Payment
from payments.services import paychangu_service
from django.utils import timezone


class Command(BaseCommand):
    help = 'Sync webhook status with payment status'

    def add_arguments(self, parser):
        parser.add_argument(
            '--tx-ref',
            type=str,
            help='Sync a specific transaction reference',
        )
        parser.add_argument(
            '--all',
            action='store_true',
            help='Sync all mismatched webhooks',
        )

    def handle(self, *args, **options):
        tx_ref = options.get('tx_ref')
        sync_all = options.get('all')

        if tx_ref:
            # Sync specific webhook
            self.stdout.write(self.style.NOTICE(f'Syncing webhook: {tx_ref}'))
            result = paychangu_service.sync_webhook_with_payment(tx_ref)
            
            if result['success']:
                self.stdout.write(self.style.SUCCESS(f"✓ {result['message']}"))
            else:
                self.stdout.write(self.style.ERROR(f"✗ {result['message']}"))
        
        elif sync_all:
            # Find all webhooks where payment is completed but webhook is not processed
            mismatched = PaymentWebhook.objects.filter(
                processed=False
            ).exclude(
                tx_ref__isnull=True
            )
            
            self.stdout.write(self.style.NOTICE(f'Found {mismatched.count()} unprocessed webhooks'))
            
            synced = 0
            failed = 0
            
            for webhook in mismatched:
                # Check if corresponding payment is completed
                payment = Payment.objects.filter(
                    tx_ref=webhook.tx_ref,
                    status='completed'
                ).first()
                
                if payment:
                    result = paychangu_service.sync_webhook_with_payment(webhook.tx_ref)
                    if result['success']:
                        synced += 1
                        self.stdout.write(f"  ✓ {webhook.tx_ref}")
                    else:
                        failed += 1
                        self.stdout.write(self.style.ERROR(f"  ✗ {webhook.tx_ref}: {result['message']}"))
            
            self.stdout.write('')
            self.stdout.write(self.style.SUCCESS(f'Results:'))
            self.stdout.write(f'  Synced: {synced}')
            self.stdout.write(f'  Failed: {failed}')
            self.stdout.write(f'  Total: {mismatched.count()}')
        
        else:
            # Show mismatched webhooks
            mismatched = PaymentWebhook.objects.filter(
                processed=False
            ).exclude(
                tx_ref__isnull=True
            )[:20]
            
            if not mismatched.exists():
                self.stdout.write(self.style.SUCCESS('✓ All webhooks are in sync'))
                return
            
            self.stdout.write(self.style.NOTICE(f'Found {mismatched.count()} unprocessed webhooks:'))
            self.stdout.write('')
            
            for webhook in mismatched:
                payment = Payment.objects.filter(tx_ref=webhook.tx_ref).first()
                payment_status = payment.status if payment else 'NOT FOUND'
                
                status_color = self.style.WARNING
                if payment and payment.status == 'completed':
                    status_color = self.style.ERROR  # Red = needs sync
                
                self.stdout.write(
                    f"  {webhook.tx_ref} | "
                    f"Webhook: {webhook.event_type} ({webhook.status}) | "
                    f"{status_color(f'Payment: {payment_status}')}"
                )
            
            self.stdout.write('')
            self.stdout.write(self.style.NOTICE('Use --all to sync all mismatched webhooks'))
            self.stdout.write(self.style.NOTICE('Use --tx-ref TX_REF to sync a specific webhook'))
