# Penalty and Rescheduling Process Documentation

## Overview

The Clemmoh Loans system implements an automated penalty and rescheduling mechanism to handle overdue loans. This document outlines the complete business process and technical logic for penalty application and automatic loan rescheduling.

## Business Process Flow

### 1. Daily Penalty Processing
- **Trigger**: Automated daily execution via Celery Beat scheduler
- **Scope**: All loans with status 'approved', 'active', or 'overdue' that have outstanding balances
- **Frequency**: Daily (typically runs once per day)

### 2. Penalty Application Logic

#### Grace Period Handling
- Loans have a configurable grace period before penalties begin
- Default grace period is set in `GracePeriodConfiguration`
- During grace period: No penalties applied, loan status remains unchanged

#### Penalty Calculation
- **Base Amount**: Calculated on remaining balance (principal + interest + existing penalties)
- **Configuration**: `PenaltyConfiguration` defines penalty amounts per day overdue
- **Types**:
  - Fixed amount (e.g., MWK 500 per day)
  - Percentage of outstanding balance (e.g., 2% per day)
- **Accumulation**: Penalties compound daily until rescheduling or payment

#### Status Updates
- Loans past grace period automatically update to 'overdue' status
- `days_overdue` field tracks actual overdue days
- `last_penalty_update` timestamp tracks last processing

### 3. Rescheduling Trigger
- **Condition**: When `effective_penalty_days > max_penalty_days`
- **max_penalty_days**: Determined by highest configured penalty day in `PenaltyConfiguration`
- **Prevention**: Loans can only be rescheduled once per overdue period

### 4. Rescheduling Process

#### Duration Extension
- Loan duration extended by weeks configured in `ReschedulingConfiguration`
- Uses shortest available duration from `InterestRateConfig` for the loan category

#### Interest Recalculation
- New interest calculated for the extension period
- Uses current market rates for the loan amount category
- Additional interest added to total loan amount

#### Loan Updates
- `due_date`: Extended by extension weeks
- `current_duration_weeks`: Increased
- `current_interest_rate`: Updated to new rate
- `total_interest`: Additional interest added
- `total_amount_to_repay`: Recalculated
- `remaining_balance`: Updated
- `status`: Reset to 'active'
- `days_overdue`: Reset to 0

#### Schedule Regeneration
- All existing loan schedules deleted
- New schedules generated based on updated loan terms
- Weekly payment amounts recalculated

## Technical Implementation

### Core Service: `PenaltyReschedulingService`

#### Main Methods

##### `apply_daily_penalties()`
```python
# Main entry point for penalty processing
result = PenaltyReschedulingService.apply_daily_penalties(
    loan_ids=None,           # Optional: specific loans to process
    processing_date=None,    # Optional: date for calculation
    apply_penalties=True,    # Whether to apply penalties
    trigger_rescheduling=True, # Whether to trigger rescheduling
    max_penalty_days=None,   # Override max penalty days
    grace_period_days=None,  # Override grace period
    force_processing=False   # Force processing despite validations
)
```

##### `_process_single_loan()`
- Processes individual loans
- Calculates effective due date
- Applies grace period logic
- Determines penalty vs rescheduling action

##### `calculate_penalty()`
```python
penalty_amount = PenaltyReschedulingService.calculate_penalty(
    loan,           # Loan instance
    days_overdue,   # Day number (1, 2, 3...)
    as_of_date      # Date for config lookup
)
```

##### `reschedule_loan()`
```python
success = PenaltyReschedulingService.reschedule_loan(
    loan,                    # Loan instance
    rescheduling_config,     # ReschedulingConfiguration
    previous_due_date,       # Original due date
    process_id               # For logging
)
```

### Data Models

#### `PenaltyConfiguration`
- `day_overdue`: Day number (1, 2, 3...)
- `penalty_type`: 'fixed' or 'percentage'
- `penalty_value`: Amount or percentage
- `effective_from/to`: Validity period

#### `GracePeriodConfiguration`
- `grace_period_days`: Days before penalties start
- `effective_from/to`: Validity period

#### `ReschedulingConfiguration`
- `extension_weeks`: Weeks to extend loan
- `effective_from/to`: Validity period

#### `LoanPenalty`
- `loan`: Foreign key to Loan
- `penalty_date`: Date penalty applied
- `days_overdue`: Day number
- `penalty_amount`: Calculated amount
- `reason`: Description

#### `LoanRescheduling`
- `loan`: Foreign key to Loan
- `previous_due_date`: Original due date
- `new_due_date`: Extended due date
- `outstanding_balance`: Balance at rescheduling
- `new_interest_amount`: Additional interest
- `extension_weeks`: Weeks extended
- `reason`: Rescheduling reason

### Key Loan Fields Updated

#### During Penalty Application
- `status`: Updated to 'overdue' when past grace period
- `days_overdue`: Current overdue days
- `total_penalties`: Cumulative penalty amount
- `total_repayment_due`: Increased by penalty
- `remaining_balance`: Increased by penalty
- `last_penalty_update`: Timestamp

#### During Rescheduling
- `due_date`: Extended
- `current_duration_weeks`: Increased
- `current_interest_rate`: Updated
- `total_interest`: Additional interest added
- `total_amount_to_repay`: Recalculated
- `remaining_balance`: Updated
- `status`: Reset to 'active'
- `days_overdue`: Reset to 0
- `amount`: Updated to principal balance

### Validation and Error Handling

#### System Prerequisites
- Database connectivity check
- Required model availability
- Critical table existence

#### Loan Validation
- Data integrity checks
- Required field validation
- Status validation

#### Configuration Validation
- Active configuration existence
- Date range validation
- Logical consistency checks

### Logging and Monitoring

#### Activity Logging
- Process start/completion
- Individual loan processing
- Penalty applications
- Rescheduling events
- Error conditions

#### Metrics Tracked
- Total loans processed
- Penalties applied count and amounts
- Reschedulings triggered
- Success rates
- Processing errors

### Celery Tasks

#### `apply_daily_penalties_task`
- Scheduled task for automated processing
- Retry logic with exponential backoff
- Comprehensive logging

#### `apply_manual_penalties_task`
- Manual execution with custom parameters
- User attribution
- Administrative controls

## Business Rules

### Penalty Rules
1. Penalties only apply after loan's full duration has passed
2. Grace period delays penalty application
3. Penalties accumulate daily until max_penalty_days
4. Penalty amounts based on remaining balance
5. Fixed penalties don't change; percentage penalties scale with balance

### Rescheduling Rules
1. Only triggers after max_penalty_days exceeded
2. One rescheduling per overdue period
3. Uses shortest available loan duration for extension
4. Recalculates interest at current market rates
5. Resets loan to active status

### Edge Cases
- Loans without explicit due_date use approval_date + duration
- Missing penalty configs use highest configured day
- Invalid configurations fall back to defaults
- Processing errors don't stop batch processing

## Configuration Examples

### Penalty Configuration
```
Day 1: 2% of outstanding balance
Day 2: 2.5% of outstanding balance
Day 3: 3% of outstanding balance
...
Day 30: 5% of outstanding balance (max_penalty_days = 30)
```

### Grace Period
```
Grace Period: 7 days
```

### Rescheduling
```
Extension: 4 weeks
Trigger: After 30 penalty days
```

## Monitoring and Alerts

### Key Metrics
- Daily penalty application success rate
- Number of loans rescheduled weekly
- Average penalty amounts
- Processing error rates

### Alerts
- Processing failures
- Configuration validation errors
- High error rates
- System prerequisite failures

## Future Enhancements

### Potential Improvements
- Configurable penalty caps
- Tiered rescheduling options
- Customer notification preferences
- Penalty waiver workflows
- Advanced analytics and reporting</content>
<parameter name="filePath">c:\Users\Clyven Wakisa\My-Projects\clemmoh-loans\penalty_rescheduling_documentation.md