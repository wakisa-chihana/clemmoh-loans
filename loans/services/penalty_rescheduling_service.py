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
    def apply_daily_penalties(loan_ids=None, processing_date=None, apply_penalties=True, 
                            trigger_rescheduling=True, max_penalty_days=None, 
                            grace_period_days=None, force_processing=False):
        """
        Apply penalties to overdue loans that haven't reached max penalty days.
        Penalties are only applied after the loan's full duration has passed.
        
        Args:
            loan_ids: List of specific loan IDs to process (None for all overdue loans)
            processing_date: Date for penalty calculation (defaults to today)
            apply_penalties: Whether to apply penalties
            trigger_rescheduling: Whether to trigger rescheduling
            max_penalty_days: Override max penalty days (None uses config)
            grace_period_days: Override grace period days (None uses config)
            force_processing: Force processing even if validations fail
        
        Robust implementation with comprehensive error handling, validation, and logging.
        """
        process_id = f"penalty_run_{timezone.now().strftime('%Y%m%d_%H%M%S')}"
        today = processing_date or timezone.now().date()
        
        try:
            # Log start of penalty application process
            log_activity(
                action='penalty_process_started',
                description=f'Penalty application process started for {today}',
                metadata={
                    'process_date': str(today),
                    'process_id': process_id
                }
            )
            
            # Validate system prerequisites
            if not PenaltyReschedulingService._validate_system_prerequisites():
                raise ValueError("System prerequisites validation failed")
            
            # Get approved/active/overdue loans that have outstanding balances
            loan_queryset = Loan.objects.filter(
                status__in=['approved', 'active', 'overdue'],
                remaining_balance__gt=0  # Only apply penalties if there's still money owed
            ).select_related('user').prefetch_related('penalties', 'reschedulings')
            
            # Filter by specific loan IDs if provided
            if loan_ids:
                loan_queryset = loan_queryset.filter(id__in=loan_ids)
            
            overdue_loans = loan_queryset
            
            # Validate loan data integrity
            valid_loans = []
            invalid_loans = []
            
            for loan in overdue_loans:
                if PenaltyReschedulingService._validate_loan_data(loan):
                    valid_loans.append(loan)
                else:
                    invalid_loans.append(loan)
                    log_activity(
                        action='penalty_loan_validation_failed',
                        description=f'Loan {loan.id} failed data validation',
                        obj=loan,
                        metadata={'process_id': process_id, 'validation_errors': 'Data integrity check failed'}
                    )
            
            # Log validation results
            log_activity(
                action='penalty_validation_completed',
                description=f'Loan validation completed: {len(valid_loans)} valid, {len(invalid_loans)} invalid',
                metadata={
                    'process_id': process_id,
                    'valid_loans_count': len(valid_loans),
                    'invalid_loans_count': len(invalid_loans),
                    'invalid_loan_ids': [loan.id for loan in invalid_loans]
                }
            )
            
            # Get configuration with validation and overrides
            rescheduling_config = ReschedulingConfiguration.get_active_config(today)
            grace_period_config = GracePeriodConfiguration.get_active_config(today)
            
            # Validate configurations
            if rescheduling_config and not PenaltyReschedulingService._validate_rescheduling_config(rescheduling_config):
                log_activity(
                    action='penalty_config_warning',
                    description='Rescheduling configuration validation failed, using defaults',
                    metadata={'process_id': process_id, 'config_id': rescheduling_config.id}
                )
                rescheduling_config = None
            
            # Use override values if provided, otherwise get from config
            if max_penalty_days is None:
                if rescheduling_config:
                    max_penalty_days = rescheduling_config.get_max_penalty_days()
                else:
                    max_penalty_days = None
            
            if grace_period_days is None:
                grace_period_days = grace_period_config.grace_period_days if grace_period_config else 0
            
            log_activity(
                action='penalty_config_loaded',
                description=f'Configuration loaded: max_penalty_days={max_penalty_days}, grace_period_days={grace_period_days}',
                metadata={
                    'process_id': process_id,
                    'max_penalty_days': max_penalty_days,
                    'grace_period_days': grace_period_days,
                    'rescheduling_config_id': rescheduling_config.id if rescheduling_config else None,
                    'grace_config_id': grace_period_config.id if grace_period_config else None,
                    'overrides_used': {
                        'max_penalty_days': max_penalty_days is not None,
                        'grace_period_days': grace_period_days is not None
                    }
                }
            )
            
            penalties_applied = []
            reschedulings_triggered = []
            processing_errors = []
            analysis = {
                'total_loans_checked': len(valid_loans),
                'loans_checked': [{'id': loan.id, 'user': str(loan.user), 'amount': float(loan.amount)} for loan in valid_loans],
                'loans_skipped': [],
                'loans_with_penalties': [],
                'loans_rescheduled': [],
                'processing_errors': []
            }
            
            # Process each loan with individual error handling
            for loan in valid_loans:
                try:
                    result = PenaltyReschedulingService._process_single_loan(
                        loan, today, max_penalty_days, grace_period_days, 
                        rescheduling_config, process_id, apply_penalties, trigger_rescheduling
                    )
                    
                    if result['type'] == 'penalty_applied':
                        penalties_applied.append((loan.id, result['amount']))
                        analysis['loans_with_penalties'].append({
                            'loan_id': loan.id,
                            'penalty_amount': result['amount'],
                            'days_overdue': result['days_overdue']
                        })
                    elif result['type'] == 'rescheduling_triggered':
                        reschedulings_triggered.append(loan.id)
                        analysis['loans_rescheduled'].append(loan.id)
                    elif result['type'] == 'skipped':
                        analysis['loans_skipped'].append({
                            'loan_id': loan.id,
                            'reason': result['reason']
                        })
                        
                except Exception as e:
                    processing_errors.append({
                        'loan_id': loan.id,
                        'error': str(e),
                        'error_type': type(e).__name__
                    })
                    analysis['processing_errors'].append({
                        'loan_id': loan.id,
                        'error': str(e)
                    })
                    
                    log_activity(
                        action='penalty_loan_processing_error',
                        description=f'Error processing loan {loan.id}: {str(e)}',
                        obj=loan,
                        metadata={
                            'process_id': process_id,
                            'error': str(e),
                            'error_type': type(e).__name__
                        }
                    )
            
            # Log completion with comprehensive results
            success_rate = (len(valid_loans) - len(processing_errors)) / len(valid_loans) * 100 if valid_loans else 100
            
            log_activity(
                action='penalty_process_completed',
                description=f'Penalty application process completed: {len(penalties_applied)} penalties applied, {len(reschedulings_triggered)} reschedulings triggered, {len(processing_errors)} errors',
                metadata={
                    'process_id': process_id,
                    'total_loans_checked': analysis['total_loans_checked'],
                    'penalties_applied': len(penalties_applied),
                    'reschedulings_triggered': len(reschedulings_triggered),
                    'loans_skipped': len(analysis['loans_skipped']),
                    'processing_errors': len(processing_errors),
                    'success_rate': round(success_rate, 2),
                    'invalid_loans': len(invalid_loans)
                }
            )
            
            # Log final summary
            log_activity(
                action='penalty_batch_summary',
                description=f'Batch {process_id} completed with {round(success_rate, 1)}% success rate',
                metadata={
                    'process_id': process_id,
                    'success_rate': round(success_rate, 2),
                    'total_processed': len(valid_loans),
                    'successful': len(valid_loans) - len(processing_errors),
                    'failed': len(processing_errors)
                }
            )
            
            return {
                'penalties_applied': penalties_applied,
                'reschedulings_triggered': reschedulings_triggered,
                'analysis': analysis,
                'process_id': process_id,
                'success_rate': success_rate,
                'processing_errors': processing_errors
            }
            
        except Exception as e:
            # Log critical process failure
            log_activity(
                action='penalty_process_critical_error',
                description=f'Critical error in penalty application process: {str(e)}',
                metadata={
                    'process_id': process_id,
                    'error': str(e),
                    'error_type': type(e).__name__,
                    'stage': 'process_initialization'
                }
            )
            # Re-raise to ensure calling code knows about the failure
            raise
    
    @staticmethod
    def _validate_system_prerequisites():
        """
        Validate that all required system components are available and functional.
        """
        try:
            # Check database connectivity
            from django.db import connection
            cursor = connection.cursor()
            
            # Check required models exist
            from loans.models import Loan, PenaltyConfiguration
            from django.apps import apps
            
            required_models = [
                'loans.Loan',
                'loans.PenaltyConfiguration', 
                'loans.ReschedulingConfiguration',
                'logs.ActivityLog'
            ]
            
            for model_path in required_models:
                try:
                    apps.get_model(model_path)
                except LookupError:
                    log_activity(
                        action='penalty_system_validation_error',
                        description=f'Required model not found: {model_path}',
                        metadata={'missing_model': model_path}
                    )
                    return False
            
            # Check critical database tables
            required_tables = ['loans_loan', 'loans_penaltyconfiguration', 'logs_activitylog']
            for table in required_tables:
                if not connection.introspection.table_names().count(table):
                    log_activity(
                        action='penalty_system_validation_error',
                        description=f'Required database table not found: {table}',
                        metadata={'missing_table': table}
                    )
                    return False
            
            return True
            
        except Exception as e:
            log_activity(
                action='penalty_system_validation_error',
                description=f'System prerequisite validation failed: {str(e)}',
                metadata={'error': str(e), 'error_type': type(e).__name__}
            )
            return False
    
    @staticmethod
    def _validate_loan_data(loan):
        """
        Validate that a loan has all required data for penalty processing.
        """
        try:
            # Check required fields
            required_fields = ['id', 'amount', 'remaining_balance', 'status', 'approved_at', 'current_duration_weeks']
            for field in required_fields:
                if not hasattr(loan, field) or getattr(loan, field) is None:
                    return False
            
            # Validate amounts are positive
            if loan.amount <= 0 or loan.remaining_balance < 0:
                return False
            
            # Validate status
            if loan.status not in ['approved', 'active', 'overdue']:
                return False
            
            # Validate dates
            if loan.approved_at and loan.approved_at > timezone.now():
                return False  # Future approval date is invalid
            
            # Validate duration
            if loan.current_duration_weeks <= 0 or loan.current_duration_weeks > 52:
                return False
            
            return True
            
        except Exception:
            return False
    
    @staticmethod
    def _validate_rescheduling_config(config):
        """
        Validate rescheduling configuration data.
        """
        try:
            if not config:
                return False
            
            # Check required fields
            max_penalty_days = config.get_max_penalty_days()
            if max_penalty_days is None or max_penalty_days <= 0:
                return False
            
            return True
            
        except Exception:
            return False
    
    @staticmethod
    def _apply_missing_penalties(loan, max_penalty_days, today, process_id):
        """
        Apply all missing penalties for days 1 to max_penalty_days.
        
        Returns:
            list: List of applied penalty amounts
        """
        applied_penalties = []
        
        for day in range(1, max_penalty_days + 1):
            # Check if penalty for this day already exists (any date)
            existing = loan.penalties.filter(days_overdue=day).exists()
            if not existing:
                penalty_amount = PenaltyReschedulingService.calculate_penalty(loan, day, today)
                if penalty_amount > 0:
                    PenaltyReschedulingService.create_penalty_record(loan, today, day, penalty_amount)
                    applied_penalties.append(penalty_amount)
                    
                    log_activity(
                        action='penalty_applied_catchup',
                        description=f'Applied catch-up penalty of MWK {penalty_amount} for day {day} overdue',
                        obj=loan,
                        metadata={
                            'process_id': process_id,
                            'days_overdue': day,
                            'penalty_amount': float(penalty_amount),
                            'catchup': True
                        }
                    )
        
        return applied_penalties

    @staticmethod
    def _apply_circular_daily_penalty(loan, days_overdue, today, process_id):
        """
        Apply a daily recurring/circular penalty for overdue loans.
        This allows penalties to repeat continuously as long as the loan is overdue.
        
        Unlike _apply_missing_penalties which applies once per day-level,
        this applies a fresh penalty EVERY PROCESSING DAY the loan is overdue.
        
        Args:
            loan: Loan instance
            days_overdue: Current effective days overdue
            today: Processing date
            process_id: Process ID for logging
            
        Returns:
            Decimal: Applied penalty amount or 0 if not applied
        """
        # Check if penalty already applied TODAY (prevent double-application on same day)
        # This is the key difference from non-circular: we allow penalties to recur on different days
        today_penalty = loan.penalties.filter(penalty_date=today).count()
        
        # If already applied a penalty today, skip (prevent double-application)
        if today_penalty > 0:
            return Decimal('0')
        
        # Apply a daily recurring penalty based on current overdue status
        # Use the configured penalty for the current days_overdue level
        penalty_amount = PenaltyReschedulingService.calculate_penalty(loan, days_overdue, today)
        
        if penalty_amount > 0:
            PenaltyReschedulingService.create_penalty_record(
                loan, today, days_overdue, penalty_amount
            )
            
            log_activity(
                action='penalty_applied_circular_daily',
                description=f'Applied daily circular penalty of MWK {penalty_amount} (day {days_overdue} overdue)',
                obj=loan,
                metadata={
                    'process_id': process_id,
                    'penalty_type': 'circular_daily',
                    'days_overdue': days_overdue,
                    'penalty_amount': float(penalty_amount),
                    'penalty_date': today.isoformat()
                }
            )
            
            return penalty_amount
        
        return Decimal('0')
    
    @staticmethod
    def _process_single_loan(loan, today, max_penalty_days, grace_period_days, rescheduling_config, process_id, 
                           apply_penalties=True, trigger_rescheduling=True):
        """
        Process a single loan for penalty application with comprehensive error handling.
        
        Args:
            apply_penalties: Whether to apply penalties
            trigger_rescheduling: Whether to trigger rescheduling
        
        Returns a dict with processing result.
        """
        try:
            # Calculate the effective due date (use stored due_date if available, otherwise calculate from approval + duration)
            if loan.due_date:
                effective_due_date = loan.due_date
            else:
                if not loan.approved_at:
                    return {
                        'type': 'skipped',
                        'reason': 'Loan not approved',
                        'loan_id': loan.id
                    }
                effective_due_date = loan.approved_at.date() + timezone.timedelta(weeks=loan.current_duration_weeks)
            
            # Only apply penalties if we're past the effective due date
            if today <= effective_due_date:
                return {
                    'type': 'skipped',
                    'reason': f'Not past effective due date {effective_due_date}',
                    'loan_id': loan.id
                }
                
            # Calculate days past the effective due date
            days_past_due = (today - effective_due_date).days
            
            # Apply grace period
            effective_penalty_days = max(0, days_past_due - grace_period_days)
            
            # Update loan status to overdue if past grace period and not already overdue
            if effective_penalty_days > 0 and loan.status in ['approved', 'active']:
                loan.status = 'overdue'
                loan.days_overdue = effective_penalty_days
                loan.save(update_fields=['status', 'days_overdue'])
                log_activity(
                    action='loan_status_updated_to_overdue',
                    description=f'Loan {loan.id} status updated to overdue due to {effective_penalty_days} days past due',
                    obj=loan,
                    metadata={
                        'process_id': process_id,
                        'effective_penalty_days': effective_penalty_days,
                        'effective_due_date': effective_due_date.isoformat()
                    }
                )
                
                # Send overdue notification
                Notification.objects.create(
                    user=loan.user,
                    message=f'Your loan #{loan.id} is now overdue by {effective_penalty_days} days. Please make a payment to avoid additional penalties. Current balance: MWK {loan.remaining_balance:,.2f}.',
                    type='loan_overdue'
                )
            elif effective_penalty_days > 0 and loan.status == 'overdue':
                # Update days_overdue even if already overdue
                loan.days_overdue = effective_penalty_days
                loan.save(update_fields=['days_overdue'])
            
            if effective_penalty_days <= 0:
                return {
                    'type': 'skipped',
                    'reason': f'Within grace period ({grace_period_days} days, {days_past_due} days past due)',
                    'loan_id': loan.id
                }
                
            # Apply circular daily penalty for ongoing overdue status
            # Penalties continue every day the loan is overdue (circular/continuous)
            if apply_penalties:
                penalty_amount = PenaltyReschedulingService._apply_circular_daily_penalty(
                    loan, effective_penalty_days, today, process_id
                )
                if penalty_amount > Decimal('0'):
                    log_activity(
                        action='penalty_applied_daily_circular',
                        description=f'Applied daily circular penalty of MWK {penalty_amount} for loan {loan.id} ({effective_penalty_days} days overdue)',
                        obj=loan,
                        metadata={
                            'process_id': process_id,
                            'penalty_type': 'circular_daily',
                            'effective_penalty_days': effective_penalty_days,
                            'penalty_amount': float(penalty_amount),
                            'penalty_date': today.isoformat()
                        }
                    )
                    return {
                        'type': 'penalty_applied',
                        'loan_id': loan.id,
                        'penalty_amount': float(penalty_amount),
                        'days_overdue': effective_penalty_days,
                        'penalty_type': 'circular_daily'
                    }
            
            # Optional: Trigger rescheduling after max penalty days if configured
            if trigger_rescheduling and max_penalty_days and effective_penalty_days > max_penalty_days:
                # Check if already rescheduled for this overdue period
                recent_rescheduling = loan.reschedulings.filter(
                    rescheduled_at__date__gte=effective_due_date
                ).exists()
                
                if not recent_rescheduling:
                    # First, apply catch-up penalties if needed
                    applied_penalties = PenaltyReschedulingService._apply_missing_penalties(
                        loan, max_penalty_days, today, process_id
                    )
                    
                    # Then trigger rescheduling
                    success = PenaltyReschedulingService.reschedule_loan(loan, rescheduling_config, effective_due_date, process_id)
                    if success:
                        log_activity(
                            action='penalty_rescheduling_triggered',
                            description=f'Loan {loan.id} rescheduled due to exceeding max penalty days ({max_penalty_days}) after applying {len(applied_penalties)} catch-up penalties',
                            obj=loan,
                            metadata={
                                'process_id': process_id,
                                'effective_penalty_days': effective_penalty_days,
                                'max_penalty_days': max_penalty_days,
                                'effective_due_date': effective_due_date.isoformat(),
                                'missing_penalties_applied': len(applied_penalties)
                            }
                        )
                        return {
                            'type': 'rescheduling_triggered',
                            'loan_id': loan.id,
                            'missing_penalties_applied': applied_penalties
                        }
                return {
                    'type': 'skipped',
                    'reason': 'Already rescheduled for this overdue period' if recent_rescheduling else 'Rescheduling failed',
                    'loan_id': loan.id
                }
            
            # Apply all missing penalties for days 1 to effective_penalty_days
            if not apply_penalties:
                return {
                    'type': 'skipped',
                    'reason': 'Penalty application disabled',
                    'loan_id': loan.id
                }
            
            applied_penalties = []
            total_penalty_amount = 0

            for day in range(1, effective_penalty_days + 1):
                # Check if penalty for this day already exists
                existing = loan.penalties.filter(days_overdue=day).exists()
                if not existing:
                    penalty_amount = PenaltyReschedulingService.calculate_penalty(loan, day, today)
                    if penalty_amount > 0:
                        PenaltyReschedulingService.create_penalty_record(loan, today, day, penalty_amount)
                        applied_penalties.append(penalty_amount)
                        total_penalty_amount += penalty_amount

                        log_activity(
                            action='penalty_applied',
                            description=f'Penalty of MWK {penalty_amount} applied for day {day} overdue',
                            obj=loan,
                            metadata={
                                'process_id': process_id,
                                'days_overdue': day,
                                'penalty_amount': float(penalty_amount),
                                'outstanding_balance': float(loan.remaining_balance)
                            }
                        )

            if applied_penalties:
                return {
                    'type': 'penalty_applied',
                    'loan_id': loan.id,
                    'amount': total_penalty_amount,
                    'days_overdue': effective_penalty_days,
                    'penalties_applied': len(applied_penalties)
                }
            else:
                return {
                    'type': 'skipped',
                    'reason': f'All penalties already applied for {effective_penalty_days} days overdue',
                    'loan_id': loan.id
                }
                
        except Exception as e:
            # Log the error and return error result
            log_activity(
                action='penalty_loan_processing_error',
                description=f'Error processing loan {loan.id}: {str(e)}',
                obj=loan,
                metadata={
                    'process_id': process_id,
                    'error': str(e),
                    'error_type': type(e).__name__
                }
            )
            raise  # Re-raise to be caught by caller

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
            # If no config for this day, use the highest configured day
            max_day = PenaltyConfiguration.get_max_penalty_days(as_of_date)
            if max_day and days_overdue > max_day:
                config = PenaltyConfiguration.get_penalty_config(max_day, as_of_date)
        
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
            loan.remaining_balance += penalty_amount  # Update remaining balance with penalty
            loan.last_penalty_update = timezone.now()
            loan.save(update_fields=['total_penalties', 'total_repayment_due', 'remaining_balance', 'last_penalty_update'])
            
            # Log penalty application
            log_activity(
                action='penalty_applied',
                description=f'Penalty of MWK {penalty_amount} applied for day {days_overdue} overdue',
                obj=loan,
                metadata={
                    'penalty_date': penalty_date.isoformat(),
                    'days_overdue': days_overdue,
                    'outstanding_balance': float(loan.remaining_balance),
                    'penalty_amount': float(penalty_amount)
                }
            )
            
            # Create notification for the user
            Notification.objects.create(
                user=loan.user,
                message=f'A penalty of MWK {penalty_amount} has been applied to your loan #{loan.id} for being {days_overdue} days overdue. Total accumulated penalties: MWK {loan.total_penalties}.',
                type='penalty'
            )
            
            return penalty

    @staticmethod
    def reschedule_loan(loan, rescheduling_config, previous_due_date, process_id):
        """
        Reschedule a loan by extending the due date and recalculating interest.
        
        Args:
            loan: Loan instance
            rescheduling_config: ReschedulingConfiguration instance
            previous_due_date: The effective due date before rescheduling
            process_id: Process ID for logging
        
        Returns:
            bool: Success status
        """
        try:
            with transaction.atomic():
                today = timezone.now().date()
                
                # Calculate new due date by extending from the previous effective due date
                # Use the shortest available duration for rescheduling
                
                # Calculate outstanding balance (what the borrower still owes)
                # Use the principal balance (excluding penalties) for rate calculation
                principal_balance = loan.remaining_balance - loan.total_penalties
                outstanding_balance = loan.remaining_balance  # Total amount including penalties
                
                # Find the appropriate category and duration for rescheduling
                # Similar to loan application - find shortest duration with rates for the category
                from loans.models import InterestRateConfig
                from django.db.models import Q
                
                category = InterestRateConfig.get_category_for_amount(principal_balance)
                if not category:
                    log_activity(
                        action='rescheduling_failed',
                        description=f'Failed to find category for principal balance: {principal_balance}',
                        obj=loan,
                        metadata={
                            'process_id': process_id,
                            'principal_balance': float(principal_balance),
                        }
                    )
                    return False
                
                # Find the shortest duration that has rates configured for this category
                today = timezone.now().date()
                available_durations = InterestRateConfig.objects.filter(
                    category=category,
                    effective_from__lte=today,
                    is_active=True
                ).filter(
                    Q(effective_to__isnull=True) | Q(effective_to__gte=today)
                ).values_list('duration_weeks', flat=True).distinct().order_by('duration_weeks')
                
                if not available_durations:
                    log_activity(
                        action='rescheduling_failed',
                        description=f'No durations configured for category: {category.label}',
                        obj=loan,
                        metadata={
                            'process_id': process_id,
                            'category': category.label,
                            'principal_balance': float(principal_balance),
                        }
                    )
                    return False
                
                # Use the shortest available duration for rescheduling
                extension_weeks = available_durations[0]  # Shortest duration
                new_due_date = previous_due_date + timezone.timedelta(weeks=extension_weeks)
                
                # Calculate rescheduling terms correctly
                # Use the full outstanding balance (including penalties) for rate determination
                # Calculate additional interest for the extension period
                from loans.services.loan_calculator import LoanCalculator
                calculation = LoanCalculator.calculate(
                    outstanding_balance, 
                    extension_weeks, 
                    today
                )
                
                if not calculation.get('success', False):
                    log_activity(
                        action='rescheduling_failed',
                        description=f'Failed to calculate new loan terms for rescheduling: {calculation.get("error", "Unknown error")}',
                        obj=loan,
                        metadata={
                            'process_id': process_id,
                            'outstanding_balance': float(outstanding_balance),
                            'extension_weeks': extension_weeks
                        }
                    )
                    return False
                
                # Extract the new loan terms
                # Calculator gives us: outstanding_balance + additional_interest = new_total
                # Use full precision values to avoid rounding loss
                calculator_total = calculation.get('total_repayment_full_precision', Decimal(str(calculation['total_repayment'])))
                new_interest_rate = Decimal(str(calculation['interest_rate']))
                additional_interest = calculator_total - outstanding_balance
                
                # The new total repayment due is the calculated total
                new_total_repayment = calculator_total
                
                # Update loan details for rescheduling
                previous_loan_amount = loan.amount  # Store the original loan amount
                # Keep loan.amount as the principal balance (excluding penalties)
                loan.amount = principal_balance
                loan.due_date = new_due_date
                loan.current_duration_weeks += extension_weeks
                loan.current_interest_rate = new_interest_rate
                # Add the additional interest for the extension period
                loan.total_interest += additional_interest
                loan.total_amount_to_repay = new_total_repayment
                # Total repayment due is the new calculated total minus amount already paid
                loan.total_repayment_due = new_total_repayment - loan.amount_paid
                loan.remaining_balance = loan.total_repayment_due
                loan.status = 'active'  # Reset to active after rescheduling
                loan.days_overdue = 0
                loan.last_penalty_update = timezone.now()
                loan.save()
                
                # Regenerate loan schedules with new terms
                # Delete existing schedules and create new ones based on updated loan details
                loan.schedules.all().delete()
                PenaltyReschedulingService.generate_loan_schedule(loan, today)
                
                # Create rescheduling record
                max_penalty_days = rescheduling_config.get_max_penalty_days()
                LoanRescheduling.objects.create(
                    loan=loan,
                    previous_due_date=previous_due_date,
                    new_due_date=new_due_date,
                    previous_loan_amount=previous_loan_amount,
                    outstanding_balance=outstanding_balance,
                    new_interest_amount=additional_interest,
                    extension_weeks=extension_weeks,
                    reason=f'Automatic rescheduling after {max_penalty_days} penalty days'
                )
                
                # Log rescheduling
                log_activity(
                    action='loan_rescheduled',
                    obj=loan,
                    description=f'Loan rescheduled from {previous_due_date} to {new_due_date} (+{extension_weeks} weeks)',
                    metadata={
                        'process_id': process_id,
                        'previous_due_date': previous_due_date.isoformat(),
                        'new_due_date': new_due_date.isoformat(),
                        'previous_loan_amount': float(previous_loan_amount),
                        'new_loan_amount': float(outstanding_balance),
                        'extension_weeks': extension_weeks,
                        'outstanding_balance': float(outstanding_balance),
                        'new_interest': float(additional_interest),
                        'amount': float(additional_interest),
                        'rescheduling_config_id': rescheduling_config.id
                    }
                )
                
                # Create notification for the user
                Notification.objects.create(
                    user=loan.user,
                    message=f'Your loan #{loan.id} has been automatically rescheduled due to accumulated penalties. New due date: {new_due_date.strftime("%B %d, %Y")}. Outstanding balance (including all penalties): MWK {outstanding_balance}. Additional interest for extension: MWK {additional_interest}.',
                    type='rescheduling'
                )
                
                return True
                
        except Exception as e:
            # Log error
            log_activity(
                action='rescheduling_error',
                description=f'Error rescheduling loan {loan.id}: {str(e)}',
                obj=loan,
                metadata={
                    'process_id': process_id,
                    'error': str(e),
                    'error_type': type(e).__name__,
                    'rescheduling_config_id': rescheduling_config.id if rescheduling_config else None
                }
            )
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
    def generate_loan_schedule(loan, start_date=None):
        """
        Generate repayment schedule for a loan when it's approved or rescheduled.
        Creates weekly payment entries with principal and interest breakdown.
        
        Args:
            loan: Loan instance that has been approved or rescheduled
            start_date: Optional start date for schedule generation (defaults to approval date)
            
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
                approval_date = start_date if start_date else (loan.approved_at.date() if loan.approved_at else timezone.now().date())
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
                    
                    # Create schedule entry with full precision to avoid money loss
                    LoanSchedule.objects.create(
                        loan=loan,
                        due_date=due_date,
                        principal_due=Decimal(str(principal_due)),
                        interest_due=Decimal(str(interest_due)),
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