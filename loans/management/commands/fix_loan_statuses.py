from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from loans.models import Loan
from decimal import Decimal


class Command(BaseCommand):
    help = 'Fix loan statuses based on payment amounts (active if partially paid, paid if fully paid)'

    def add_arguments(self, parser):
        parser.add_argument(
            '--loan-id',
            type=int,
            help='Fix specific loan ID',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Show what would be fixed without making changes',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        specific_loan_id = options['loan_id']
        
        self.stdout.write(
            self.style.SUCCESS(f"{'DRY RUN: ' if dry_run else ''}Fixing loan statuses based on payment amounts...")
        )
        
        # Get loans to check
        if specific_loan_id:
            loans = Loan.objects.filter(id=specific_loan_id)
        else:
            # Get all loans that might need status updates
            loans = Loan.objects.exclude(status='paid')
        
        fixed_count = 0
        
        for loan in loans:
            current_status = loan.status
            should_be_status = None
            
            # Determine what status should be based on payment amounts
            if loan.remaining_balance <= Decimal('0') and loan.amount_paid > Decimal('0'):
                # Fully paid
                should_be_status = 'paid'
                should_have_closed_date = True
            elif loan.amount_paid > Decimal('0') and loan.remaining_balance > Decimal('0'):
                # Has payments but not fully paid
                if loan.status in ['approved', 'pending', 'disbursed']:
                    should_be_status = 'active'
                    should_have_closed_date = False
                else:
                    # Already has appropriate status (active, overdue, etc.)
                    continue
            else:
                # No payments made yet, keep existing status
                continue
            
            if should_be_status and current_status != should_be_status:
                self.stdout.write(
                    f"{'Would fix' if dry_run else 'Fixing'} Loan {loan.id}:"
                )
                self.stdout.write(f"  Current status: {current_status} -> {should_be_status}")
                self.stdout.write(f"  Amount paid: MWK {loan.amount_paid:,.2f}")
                self.stdout.write(f"  Remaining balance: MWK {loan.remaining_balance:,.2f}")
                
                if not dry_run:
                    with transaction.atomic():
                        loan.status = should_be_status
                        
                        if should_be_status == 'paid' and not loan.closed_at:
                            loan.closed_at = timezone.now()
                        elif should_be_status == 'active' and loan.closed_at:
                            # Remove closed date if loan becomes active again
                            loan.closed_at = None
                        
                        loan.save()
                        
                        self.stdout.write(
                            self.style.SUCCESS(f"  ✅ Updated to {loan.status}")
                        )
                else:
                    self.stdout.write(
                        self.style.WARNING(f"  📋 Would update to {should_be_status}")
                    )
                
                fixed_count += 1
        
        if fixed_count == 0:
            self.stdout.write(
                self.style.SUCCESS("All loan statuses are already correct!")
            )
        else:
            self.stdout.write(
                self.style.SUCCESS(
                    f"{'Would fix' if dry_run else 'Fixed'} {fixed_count} loan statuses"
                )
            )