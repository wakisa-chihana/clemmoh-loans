from decimal import Decimal, ROUND_HALF_UP
from django.utils import timezone
from django.db import transaction
from loans.models import (
    Loan, LoanPenalty, PenaltyConfiguration, 
    ReschedulingConfiguration, LoanRescheduling, GracePeriodConfiguration,
    InterestRateConfig, LoanSchedule
)
from logs.utils import log_activity
from notifications.models import Notification
class PenaltyReschedulingService:
    """
    Service class for managing penalty application and automatic rescheduling of overdue loans.
    """

    @staticmethod
    def apply_daily_penalties():
        """
        Apply penalties to all overdue loans that haven't reached max penalty days.
        Penalties are only applied after the loan's full duration has passed.
        This should be run daily via a scheduled task.
        """
        today = timezone.now().date()
        
        # Get all active/overdue loans that have outstanding balances
        overdue_loans = Loan.objects.filter(
            status__in=['active', 'overdue'],
            remaining_balance__gt=0  # Only apply penalties if there's still money owed
        )
        
        rescheduling_config = ReschedulingConfiguration.get_active_config(today)
        grace_period_config = GracePeriodConfiguration.get_active_config(today)
        
        if not rescheduling_config:
            # No rescheduling config, just apply penalties indefinitely
            max_penalty_days = None
            grace_period_days = 0
        else:
            max_penalty_days = rescheduling_config.get_max_penalty_days()
            grace_period_days = grace_period_config.grace_period_days if grace_period_config else 0
        
        penalties_applied = []
        reschedulings_triggered = []
        
        for loan in overdue_loans:
            # Calculate the final payment date (approval date + duration weeks)
            if not loan.approved_at:
                continue  # Skip if not approved
                
            final_payment_date = loan.approved_at.date() + timezone.timedelta(weeks=loan.current_duration_weeks)
            
            # Only apply penalties if we're past the final payment date
            if today <= final_payment_date:
                continue
                
            # Calculate days past the final payment date
            days_past_final_date = (today - final_payment_date).days
            
            # Apply grace period if configured
            grace_period_days = loan.effective_grace_period_days
            effective_penalty_days = max(0, days_past_final_date - grace_period_days)
            
            if effective_penalty_days <= 0:
                continue
                
            if max_penalty_days and effective_penalty_days > max_penalty_days:
                # Check if already rescheduled for this period
                recent_rescheduling = loan.reschedulings.filter(
                    rescheduled_at__date__gte=final_payment_date
                ).exists()
                
                if not recent_rescheduling:
                    # Trigger rescheduling
                    success = PenaltyReschedulingService.reschedule_loan(loan, rescheduling_config)
                    if success:
                        reschedulings_triggered.append(loan.id)
                continue
            
            # Apply penalty for this day if not already applied
            existing_penalty = loan.penalties.filter(
                penalty_date=today,
                days_overdue=effective_penalty_days
            ).exists()
            
            if not existing_penalty:
                penalty_amount = PenaltyReschedulingService.calculate_penalty(loan, effective_penalty_days, today)
                if penalty_amount > 0:
                    PenaltyReschedulingService.create_penalty_record(
                        loan, today, effective_penalty_days, penalty_amount
                    )
                    penalties_applied.append((loan.id, penalty_amount))
        
        return {
            'penalties_applied': penalties_applied,
            'reschedulings_triggered': reschedulings_triggered
        }

    @staticmethod
    def calculate_penalty(loan, days_overdue, as_of_date=None):
        """
        Calculate the penalty amount for a loan on a specific day overdue.
        
        Args:
            loan: Loan instance
            days_overdue: Number of days overdue
            as_of_date: Date for config lookup (defaults to today)
        
        Returns:
            Decimal: Penalty amount to apply
        """
        if as_of_date is None:
            as_of_date = timezone.now().date()
        
        config = PenaltyConfiguration.get_penalty_config(days_overdue, as_of_date)
        if not config:
            return Decimal('0')
        
        # Use remaining balance as base for percentage calculations
        outstanding_balance = loan.remaining_balance or loan.total_repayment_due
        
        return config.calculate_penalty(outstanding_balance)

    @staticmethod
    def create_penalty_record(loan, penalty_date, days_overdue, penalty_amount):
        """
        Create a penalty record and update loan totals.
        """
        with transaction.atomic():
            # Create penalty record
            penalty = LoanPenalty.objects.create(
                loan=loan,
                penalty_date=penalty_date,
                days_overdue=days_overdue,
                penalty_amount=penalty_amount,
                reason=f'Penalty for day {days_overdue} overdue'
            )
            
            # Update loan penalty totals
            loan.total_penalties += penalty_amount
            loan.total_repayment_due += penalty_amount
            loan.last_penalty_update = timezone.now()
            loan.save(update_fields=['total_penalties', 'total_repayment_due', 'last_penalty_update'])
            
            # Log penalty application
            log_activity(
                action='penalty_applied',
                description=f'Penalty of MWK {penalty_amount} applied for day {days_overdue} overdue',
                loan_id=loan.id,
                amount=penalty_amount,
                metadata={
                    'penalty_date': penalty_date.isoformat(),
                    'days_overdue': days_overdue,
                    'outstanding_balance': float(loan.remaining_balance)
                }
            )
            
            # Create notification for the user
            Notification.objects.create(
                user=loan.user,
                message=f'A penalty of MWK {penalty_amount} has been applied to your loan #{loan.id} for being {days_overdue} days overdue.',
                type='penalty'
            )
            
            return penalty

    @staticmethod
    def reschedule_loan(loan, rescheduling_config):
        """
        Reschedule a loan by extending the due date and recalculating interest.
        
        Args:
            loan: Loan instance
            rescheduling_config: ReschedulingConfiguration instance
        
        Returns:
            bool: Success status
        """
        try:
            with transaction.atomic():
                today = timezone.now().date()
                previous_due_date = loan.due_date
                new_due_date = previous_due_date + timezone.timedelta(weeks=rescheduling_config.extension_weeks)
                
                # Calculate outstanding balance (remaining principal + accrued interest + penalties)
                outstanding_balance = loan.remaining_balance
                
                # Recalculate interest on outstanding balance for the extension period
                # Use the same interest rate category and duration logic
                category = InterestRateConfig.get_category_for_amount(outstanding_balance)
                if not category:
                    return False
                
                # For rescheduling, we'll use the extension weeks as the new duration
                rate = InterestRateConfig.get_rate(category, rescheduling_config.extension_weeks, today)
                if rate is None:
                    return False
                
                # Calculate new interest on outstanding balance
                new_interest = (outstanding_balance * Decimal(str(rate)) / Decimal('100')).quantize(
                    Decimal('0.01'), rounding=ROUND_HALF_UP
                )
                
                # Update loan details
                loan.due_date = new_due_date
                loan.current_duration_weeks += rescheduling_config.extension_weeks
                loan.current_interest_rate = rate
                loan.total_interest += new_interest
                loan.total_amount_to_repay = outstanding_balance + new_interest
                loan.total_repayment_due = loan.total_amount_to_repay + loan.total_penalties - loan.amount_paid
                loan.remaining_balance = loan.total_repayment_due
                loan.status = 'active'  # Reset to active after rescheduling
                loan.days_overdue = 0
                loan.save()
                
                # Create rescheduling record
                max_penalty_days = rescheduling_config.get_max_penalty_days()
                LoanRescheduling.objects.create(
                    loan=loan,
                    previous_due_date=previous_due_date,
                    new_due_date=new_due_date,
                    outstanding_balance=outstanding_balance,
                    new_interest_amount=new_interest,
                    extension_weeks=rescheduling_config.extension_weeks,
                    reason=f'Automatic rescheduling after {max_penalty_days} penalty days'
                )
                
                # Log rescheduling
                log_activity(
                    action='loan_rescheduled',
                    description=f'Loan rescheduled from {previous_due_date} to {new_due_date} (+{rescheduling_config.extension_weeks} weeks)',
                    loan_id=loan.id,
                    amount=new_interest,
                    metadata={
                        'previous_due_date': previous_due_date.isoformat(),
                        'new_due_date': new_due_date.isoformat(),
                        'extension_weeks': rescheduling_config.extension_weeks,
                        'outstanding_balance': float(outstanding_balance),
                        'new_interest': float(new_interest)
                    }
                )
                
                # Create notification for the user
                Notification.objects.create(
                    user=loan.user,
                    message=f'Your loan #{loan.id} has been automatically rescheduled. New due date: {new_due_date.strftime("%B %d, %Y")}. Additional interest: MWK {new_interest}.',
                    type='rescheduling'
                )
                
                return True
                
        except Exception as e:
            # Log error
            print(f"Error rescheduling loan {loan.id}: {e}")
            return False

    @staticmethod
    def get_loan_penalty_summary(loan):
        """
        Get a summary of penalties applied to a loan.
        
        Args:
            loan: Loan instance
        
        Returns:
            dict: Penalty summary
        """
        penalties = loan.penalties.all().order_by('penalty_date')
        
        return {
            'total_penalties': sum(p.penalty_amount for p in penalties),
            'penalty_count': penalties.count(),
            'penalties_by_day': [
                {
                    'date': p.penalty_date,
                    'days_overdue': p.days_overdue,
                    'amount': p.penalty_amount,
                    'reason': p.reason
                } for p in penalties
            ]
        }

    @staticmethod
    def get_loan_rescheduling_history(loan):
        """
        Get rescheduling history for a loan.
        
        Args:
            loan: Loan instance
        
        Returns:
            list: List of rescheduling events
        """
        reschedulings = loan.reschedulings.all().order_by('-rescheduled_at')
        
        return [
            {
                'rescheduled_at': r.rescheduled_at,
                'previous_due_date': r.previous_due_date,
                'new_due_date': r.new_due_date,
                'outstanding_balance': r.outstanding_balance,
                'new_interest_amount': r.new_interest_amount,
                'extension_weeks': r.extension_weeks,
                'reason': r.reason
            } for r in reschedulings
        ]

    @staticmethod
    def generate_loan_schedule(loan):
        """
        Generate repayment schedule for a loan when it's approved.
        Creates weekly payment entries with principal and interest breakdown.
        
        Args:
            loan: Loan instance that has been approved
            
        Returns:
            bool: Success status
        """
        try:
            # Check if schedules already exist to prevent recursion
            if loan.schedules.exists():
                return True
                
            with transaction.atomic():
                # Validate required fields
                if not loan.amount or loan.amount <= 0:
                    raise ValueError("Loan amount must be positive")
                
                duration_weeks = loan.current_duration_weeks
                if not duration_weeks or duration_weeks <= 0 or duration_weeks > 52:
                    raise ValueError("Loan duration must be positive and not exceed 52 weeks")
                
                # Delete any existing schedules for this loan (in case of re-approval)
                loan.schedules.all().delete()
                
                # Calculate schedule details
                total_amount = float(loan.amount)
                total_interest = float(loan.total_interest or 0)
                
                # Calculate weekly breakdown
                weekly_principal = total_amount / duration_weeks
                weekly_interest = total_interest / duration_weeks
                
                # Generate weekly schedule entries
                approval_date = loan.approved_at.date() if loan.approved_at else timezone.now().date()
                current_date = approval_date
                remaining_principal = total_amount
                
                for week in range(1, duration_weeks + 1):
                    # Calculate due date for this week
                    due_date = current_date + timezone.timedelta(weeks=week)
                    
                    # For the last payment, adjust to ensure exact amounts
                    if week == duration_weeks:
                        principal_due = remaining_principal
                        interest_due = total_interest - (weekly_interest * (duration_weeks - 1))
                    else:
                        principal_due = weekly_principal
                        interest_due = weekly_interest
                        remaining_principal -= principal_due
                    
                    # Create schedule entry
                    LoanSchedule.objects.create(
                        loan=loan,
                        due_date=due_date,
                        principal_due=Decimal(str(principal_due)).quantize(Decimal('0.01')),
                        interest_due=Decimal(str(interest_due)).quantize(Decimal('0.01')),
                        penalties_due=Decimal('0')
                    )
                
                # Log schedule generation (avoid passing loan object to prevent recursion)
                log_activity(
                    action='loan_schedule_generated',
                    description=f'Loan repayment schedule generated with {duration_weeks} weekly payments',
                    obj=None,  # Don't pass loan object to avoid recursion
                    metadata={
                        'loan_id': loan.id,
                        'duration_weeks': duration_weeks,
                        'weekly_principal': round(weekly_principal, 2),
                        'weekly_interest': round(weekly_interest, 2),
                        'total_principal': total_amount,
                        'total_interest': total_interest
                    }
                )
                
                return True
                
        except Exception as e:
            # Log error (avoid passing loan object)
            print(f"Error generating loan schedule for loan {loan.id}: {e}")
            log_activity(
                action='loan_schedule_generation_failed',
                description=f'Failed to generate loan schedule: {str(e)}',
                obj=None,  # Don't pass loan object
                metadata={
                    'loan_id': loan.id,
                    'error': str(e)
                }
            )
            return False