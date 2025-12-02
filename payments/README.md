# Payment Verification System

## Overview
Automated payment verification system for PayChangu transactions with retry mechanisms and background processing.

## Features

✅ **Instant Verification** - Webhook-based immediate payment verification  
✅ **5 Retry Attempts** - Automatic retry with exponential backoff  
✅ **Background Processing** - Celery tasks for failed verifications  
✅ **Duplicate Prevention** - Smart detection to prevent double-processing  
✅ **Loan Balance Clearing** - Automatic loan balance updates  
✅ **Status Tracking** - Comprehensive logging and status monitoring  

## Payment Flow

1. **Payment Initiated**
   - User selects loan and amount
   - System generates unique `tx_ref` (format: `LOAN{id}_{uuid}_{timestamp}`)
   - PaymentWebhook record created with status 'pending'
   - Payment record created with status 'pending'

2. **Payment Made**
   - User completes payment on PayChangu
   - PayChangu sends webhook notification

3. **Verification Process** (Automatic)
   - Webhook received → triggers verification
   - System calls PayChangu API with `tx_ref`
   - Verifies transaction status and amount
   - **Database check first** - prevents duplicates
   - **Up to 5 retry attempts** with exponential backoff

4. **Balance Clearing** (On Success)
   - Payment status → 'completed'
   - Verification status → 'verified'
   - Loan balance recalculated from all completed payments
   - Loan status updated (active → paid when balance = 0)

## Retry Logic

### Exponential Backoff
- Attempt 1: Immediate
- Attempt 2: 2 seconds delay
- Attempt 3: 4 seconds delay
- Attempt 4: 8 seconds delay
- Attempt 5: 16 seconds delay

### Retry Conditions
- ✅ Network errors (timeout, connection error)
- ✅ Temporary API failures
- ✅ Processing errors
- ❌ Permanent failures (not found, cancelled, expired)

## Database Schema

### PaymentWebhook Model
- `tx_ref` - Unique transaction reference
- `verification_attempts` - Count of verification attempts (max: 5)
- `verification_status` - Current status (pending, verifying, verified, failed)
- `is_verified` - Boolean flag
- `processed` - Boolean flag
- `verification_data` - JSON data from PayChangu API

### Payment Model
- `tx_ref` - Matches webhook tx_ref
- `status` - Payment status (pending, completed, failed)
- `verification_status` - Verification status
- `amount` - Payment amount
- `loan` - Foreign key to Loan

## Management Commands

### Verify Specific Payment
```bash
python manage.py verify_payments --tx-ref LOAN123_abc123_1234567890
```

### Verify All Pending Payments
```bash
python manage.py verify_payments --all
```

### Check Pending Payments (Last 24 Hours)
```bash
python manage.py verify_payments
```

### Force Re-verification
```bash
python manage.py verify_payments --tx-ref LOAN123_abc123_1234567890 --force
```

## API Endpoints

### User Endpoints
- `GET /payments/api/user-loans/` - Get user's payable loans
- `POST /payments/api/initiate-payment/` - Initiate payment
- `GET /payments/api/payment-history/` - Get payment history
- `POST /payments/api/verify-payment/` - Manual verification trigger
- `GET /payments/api/payment-status/<tx_ref>/` - Check payment status

### Webhook Endpoint
- `POST /payments/webhook/` - PayChangu webhook receiver (public)

## Background Tasks (Celery)

### Automatic Tasks
```python
# Every 30 minutes - verify pending payments
'background-payment-verification': {
    'task': 'payments.background_verify_payments',
    'schedule': crontab(minute='*/30'),
    'args': (24,)  # Last 24 hours
}

# Every 2 hours - retry failed verifications
'retry-failed-verifications': {
    'task': 'payments.retry_failed_verifications',
    'schedule': crontab(minute=0, hour='*/2'),
}
```

### Manual Task Trigger
```python
from payments.tasks import verify_payment_task
verify_payment_task.delay('LOAN123_abc123_1234567890')
```

## Configuration (settings.py)

```python
# PayChangu API Keys
PAYCHANGU_PUBLIC_KEY = 'pub-test-...'
PAYCHANGU_SECRET_KEY = 'sec-test-...'

# Payment Settings
PAYMENT_VERIFICATION_TIMEOUT = 15  # seconds
PAYMENT_MAX_RETRIES = 5

# External URL (for webhooks)
EXTERNAL_DOMAIN = 'your-domain.devtunnels.ms'
USE_HTTPS = True
```

## Debugging

### Check Payment Status
```python
from payments.services import paychangu_service
status = paychangu_service.get_payment_status('LOAN123_abc123_1234567890')
print(status)
```

### Check Webhook Status
```python
from payments.models import PaymentWebhook
webhook = PaymentWebhook.objects.get(tx_ref='LOAN123_abc123_1234567890')
print(f"Status: {webhook.verification_status}")
print(f"Attempts: {webhook.verification_attempts}/5")
print(f"Verified: {webhook.is_verified}")
print(f"Processed: {webhook.processed}")
print(f"Errors: {webhook.processing_errors}")
```

### Check Loan Balance
```python
from loans.models import Loan
loan = Loan.objects.get(id=123)
print(f"Amount Paid: {loan.amount_paid}")
print(f"Remaining: {loan.remaining_balance}")
print(f"Status: {loan.status}")
```

## Error Handling

### Common Issues

1. **Payment not verifying**
   - Check webhook record exists
   - Verify API keys are correct
   - Check network connectivity to PayChangu API
   - Run manual verification: `python manage.py verify_payments --tx-ref TX_REF`

2. **Duplicate payments**
   - System automatically detects and prevents duplicates
   - Uses tx_ref to match payments
   - Recalculates balance from all completed payments

3. **Balance not updating**
   - Check payment status is 'completed'
   - Verify verification_status is 'verified'
   - Check loan.total_amount_to_repay is set correctly
   - Run: `paychangu_service.verify_and_process_payment(tx_ref, force_reverify=True)`

## Logging

All payment operations are logged with context:
```python
import logging
logger = logging.getLogger('payments')
```

Log levels:
- INFO: Successful operations
- WARNING: Verification failures (retryable)
- ERROR: Critical errors and exceptions

## Testing

### Development Mode
In DEBUG mode, the system can use local payment records for verification when PayChangu API is unavailable.

### Test Payment Flow
1. Create test loan
2. Initiate payment with small amount
3. Complete payment on PayChangu test environment
4. Check webhook received
5. Verify payment processed
6. Check loan balance updated

## Security

- CSRF exempt on webhook endpoint (PayChangu can't send CSRF token)
- Webhook signature verification (optional - implement if PayChangu supports)
- All user endpoints require authentication
- Payment amount validated against loan balance
- Duplicate prevention at multiple levels

## Production Checklist

- [ ] Set production PayChangu API keys
- [ ] Configure EXTERNAL_DOMAIN for webhooks
- [ ] Set up Celery worker and beat scheduler
- [ ] Configure proper logging
- [ ] Set up monitoring for failed payments
- [ ] Test webhook connectivity
- [ ] Enable HTTPS
- [ ] Review ALLOWED_HOSTS and CSRF_TRUSTED_ORIGINS
