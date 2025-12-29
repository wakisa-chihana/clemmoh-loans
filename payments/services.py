"""
PayChangu Payment Service Module

This module handles all PayChangu payment operations including:
- Payment verification using PayChangu API
- Background payment processing
- Loan balance clearing
- Retry mechanisms for failed verifications
"""

import requests
import logging
import time
from decimal import Decimal
from typing import Dict, Any, Optional, Tuple
from django.conf import settings
from django.utils import timezone
from django.db import transaction
from django.db import models
from django.db.models import Sum
from django.core.exceptions import ObjectDoesNotExist
from .models import Payment, PaymentWebhook
from loans.models import Loan
from logs.utils import log_payment_activity, log_activity, log_security_event
from logs.models import PaymentAudit
from notifications.models import Notification

logger = logging.getLogger(__name__)

class PayChanguService:
    """Service class for PayChangu payment operations."""
    
    def __init__(self):
        self.api_base_url = "https://api.paychangu.com"
        self.secret_key = getattr(settings, 'PAYCHANGU_SECRET_KEY', '')
        self.public_key = getattr(settings, 'PAYCHANGU_PUBLIC_KEY', '')
        
        if not self.secret_key:
            logger.error("PAYCHANGU_SECRET_KEY not configured in settings")
            raise ValueError("PayChangu secret key not configured")
    
    def get_headers(self) -> Dict[str, str]:
        """Get standard headers for PayChangu API requests."""
        return {
            'Accept': 'application/json',
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {self.secret_key}'
        }
    
    def _calculate_retry_delay(self, attempt: int) -> float:
        """Calculate exponential backoff delay for retry attempts."""
        base_delay = 2.0
        max_delay = 60.0
        delay = min(base_delay * (2 ** attempt), max_delay)
        return delay
    
    def verify_payment(self, tx_ref: str, retry_count: int = 0, force_api_call: bool = False) -> Tuple[bool, Dict[str, Any]]:
        """
        Verify a payment with PayChangu API.
        
        IMPORTANT: Checks database FIRST to avoid unnecessary API calls for already cleared payments.
        
        Args:
            tx_ref: Transaction reference from PayChangu
            retry_count: Current retry attempt count
            force_api_call: If True, skip database cache and always call PayChangu API
            
        Returns:
            Tuple of (success: bool, data: dict)
        """
        # Log verification attempt
        log_activity(
            action="payment.verification_started",
            description=f"Starting payment verification for tx_ref: {tx_ref}",
            metadata={
                'tx_ref': tx_ref,
                'retry_count': retry_count,
                'force_api_call': force_api_call,
                'verification_type': 'paychangu_api'
            }
        )
        
        try:
            # STEP 1: Check database FIRST - avoid unnecessary API calls (unless forced)
            if not force_api_call:
                logger.info(f"🔍 Checking if payment {tx_ref} is already cleared...")
                existing_payment = Payment.objects.filter(
                    tx_ref=tx_ref,
                    status='completed'
                ).select_related('loan').first()
                
                if existing_payment and existing_payment.loan:
                    # Payment exists and is completed - check if balance was already cleared
                    loan = existing_payment.loan
                    if loan.amount_paid >= existing_payment.amount:
                        logger.info(f"✓ Payment {tx_ref} already cleared - Amount: MWK {existing_payment.amount:,.2f}")
                        logger.info(f"  Loan #{loan.id} paid: MWK {loan.amount_paid:,.2f} / MWK {loan.total_amount_to_repay:,.2f}")
                        
                        # Log cached payment found
                        log_payment_activity(
                            payment=existing_payment,
                            action="cached_verification",
                            description="Payment already verified and cleared from database cache",
                            metadata={
                                'tx_ref': tx_ref,
                                'cached_amount': float(existing_payment.amount),
                                'loan_paid': float(loan.amount_paid),
                                'source': 'database_cache'
                            }
                        )
                        
                        return True, {
                            'status': 'successful',
                            'tx_ref': tx_ref,
                            'amount': float(existing_payment.amount),
                            'loan_id': loan.id,
                            'already_cleared': True,
                            'source': 'database_cache'
                        }
            else:
                logger.info(f"🔄 Force API call - skipping database cache check")
            
            # STEP 2: Dev mode simulation (after database check, unless forced)
            if settings.DEBUG and not force_api_call:
                try:
                    # Check for ANY payment record (completed or pending)
                    dev_payment = Payment.objects.filter(
                        tx_ref=tx_ref,
                    ).select_related('loan').first()
                    
                    # Also check webhook
                    dev_webhook = PaymentWebhook.objects.filter(
                        tx_ref=tx_ref,
                    ).select_related('loan').first()
                    
                    # If payment exists and has a loan, simulate success for testing
                    if dev_payment and dev_payment.loan:
                        logger.warning(f"[DEV MODE] Simulating successful payment for {tx_ref} - Amount: {dev_payment.amount}")
                        return True, {
                            'status': 'successful',
                            'tx_ref': tx_ref,
                            'amount': float(dev_payment.amount),
                            'loan_id': dev_payment.loan_id,
                            'source': 'dev_mode_simulation',
                        }
                    elif dev_webhook and dev_webhook.loan:
                        logger.warning(f"[DEV MODE] Simulating successful payment from webhook for {tx_ref} - Amount: {dev_webhook.amount}")
                        return True, {
                            'status': 'successful',
                            'tx_ref': tx_ref,
                            'amount': float(dev_webhook.amount),
                            'loan_id': dev_webhook.loan_id,
                            'source': 'dev_mode_webhook_simulation',
                        }
                except Exception as e:
                    logger.warning(f"[DEV] Error in dev mode simulation for {tx_ref}: {e}")

            # STEP 3: Call PayChangu API with correct endpoint format
            url = f"{self.api_base_url}/verify-payment/{tx_ref}"
            headers = self.get_headers()
            
            logger.info(f"📡 Calling PayChangu API: {url}")
            logger.info(f"   Attempt {retry_count + 1}/5")
            
            # Use configurable timeout from settings
            timeout = getattr(settings, 'PAYMENT_VERIFICATION_TIMEOUT', 15)
            response = requests.get(url, headers=headers, timeout=timeout)
            
            # Log the response for debugging
            logger.info(f"   Response Status: {response.status_code}")
            logger.debug(f"   Response Body: {response.text}")
            
            if response.status_code == 200:
                # Parse PayChangu response format:
                # {
                #   "status": "success",
                #   "data": {
                #     "status": "success",
                #     "amount": 1000,
                #     "currency": "MWK",
                #     "tx_ref": "...",
                #     "authorization": {...}
                #   }
                # }
                response_json = response.json()
                
                # Check top-level status
                top_level_status = response_json.get('status', '').lower()
                if top_level_status != 'success':
                    logger.warning(f"❌ API returned top-level status: {top_level_status} for {tx_ref}")
                    return False, response_json
                
                # Extract nested data object
                payment_data = response_json.get('data', {})
                if not payment_data:
                    logger.error(f"❌ No 'data' object in response for {tx_ref}")
                    return False, response_json
                
                # Check payment status within data object
                payment_status = payment_data.get('status', '').lower()
                if payment_status not in ['successful', 'completed', 'success']:
                    logger.warning(f"❌ Payment status: {payment_status} for {tx_ref}")
                    return False, response_json
                
                # Extract payment details
                amount = payment_data.get('amount')
                currency = payment_data.get('currency', 'MWK')
                
                logger.info(f"✅ Payment verified successfully: {tx_ref}")
                logger.info(f"   Amount: {amount} {currency}")
                logger.info(f"   Status: {payment_status}")
                
                # Log successful API verification
                log_activity(
                    action="payment.api_verification_success",
                    description=f"Payment successfully verified via PayChangu API",
                    metadata={
                        'tx_ref': tx_ref,
                        'amount': amount,
                        'currency': currency,
                        'status': payment_status,
                        'retry_count': retry_count,
                        'api_response_time': 'logged_separately'
                    }
                )
                
                # Return success with flattened data for easier processing
                return True, {
                    'status': payment_status,
                    'amount': amount,
                    'currency': currency,
                    'tx_ref': payment_data.get('tx_ref', tx_ref),
                    'transaction_id': payment_data.get('transaction_id', tx_ref),
                    'authorization': payment_data.get('authorization'),
                    'raw_response': response_json
                }
                    
            elif response.status_code == 404:
                logger.warning(f"❌ Payment not found: {tx_ref}")
                return False, {'error': 'Payment not found', 'status_code': 404}
                
            else:
                logger.error(f"❌ PayChangu API error: {response.status_code} - {response.text}")
                return False, {'error': 'API Error', 'status_code': response.status_code, 'response': response.text}
                
        except requests.exceptions.Timeout:
            logger.error(f"⏱️ Timeout verifying payment: {tx_ref}")
            log_activity(
                action="payment.verification_timeout",
                description=f"Payment verification timeout for tx_ref: {tx_ref}",
                metadata={'tx_ref': tx_ref, 'retry_count': retry_count, 'error_type': 'timeout'}
            )
            return False, {'error': 'Request timeout'}
            
        except requests.exceptions.ConnectionError:
            logger.error(f"🔌 Connection error verifying payment: {tx_ref}")
            log_activity(
                action="payment.verification_connection_error",
                description=f"Connection error during payment verification for tx_ref: {tx_ref}",
                metadata={'tx_ref': tx_ref, 'retry_count': retry_count, 'error_type': 'connection_error'}
            )
            return False, {'error': 'Connection error'}
            
        except Exception as e:
            logger.error(f"💥 Unexpected error verifying payment {tx_ref}: {str(e)}")
            import traceback
            logger.error(f"   Traceback:\n{traceback.format_exc()}")
            
            log_activity(
                action="payment.verification_error",
                description=f"Unexpected error during payment verification for tx_ref: {tx_ref}",
                metadata={
                    'tx_ref': tx_ref,
                    'retry_count': retry_count,
                    'error': str(e),
                    'error_type': type(e).__name__
                }
            )
            
            return False, {'error': f'Unexpected error: {str(e)}'}
    
    def process_verified_payment(self, webhook: PaymentWebhook, verification_data: Dict[str, Any]) -> bool:
        """
        Process a verified payment by updating loan balance and creating payment record.
        Saves ALL PayChangu API response data to PaymentWebhook and uses API-returned amount.
        
        Args:
            webhook: PaymentWebhook instance
            verification_data: Data from PayChangu verification (flattened response with 'raw_response')
            
        Returns:
            bool: Success status
        """
        # Log payment processing start
        log_activity(
            action="payment.processing_started",
            description=f"Starting payment processing for webhook {webhook.pk}",
            metadata={
                'webhook_id': webhook.pk,
                'tx_ref': webhook.tx_ref,
                'webhook_amount': float(webhook.amount) if webhook.amount else None,
                'api_verification_data_keys': list(verification_data.keys())
            }
        )
        
        try:
            # Ensure webhook has loan - extract from tx_ref if needed
            if not webhook.loan and webhook.tx_ref:
                try:
                    # Extract loan_id from tx_ref (format: LOAN{id}_...)
                    if webhook.tx_ref.startswith('LOAN'):
                        loan_id = int(webhook.tx_ref.split('_')[0][4:])
                        webhook.loan = Loan.objects.get(id=loan_id)
                        webhook.save(update_fields=['loan'])
                        logger.info(f"✓ Linked webhook to Loan #{loan_id}")
                except (ValueError, IndexError, Loan.DoesNotExist) as e:
                    logger.error(f"❌ Could not extract loan from tx_ref {webhook.tx_ref}: {e}")
            
            if not webhook.loan:
                logger.error(f"❌ Cannot process payment - no loan associated with {webhook.tx_ref}")
                return False
            
            # Extract amount from API response (CRITICAL: use API amount, not webhook amount)
            api_amount = Decimal(str(verification_data.get('amount', 0)))
            if api_amount <= 0:
                logger.error(f"❌ Invalid amount from API: {api_amount}")
                return False
            
            logger.info(f"💰 API returned amount: MWK {api_amount:,.2f}")
            
            # Prepare webhook data from API response (will update inside transaction)
            raw_response = verification_data.get('raw_response', {})
            payment_data = raw_response.get('data', {}) if raw_response else {}
            
            with transaction.atomic():
                # Check for duplicate payment records
                existing_payment = Payment.objects.filter(
                    tx_ref=webhook.tx_ref
                ).first()
                
                if existing_payment:
                    if existing_payment.status == 'completed':
                        logger.info(f"Payment already exists and completed: {webhook.tx_ref}")
                        # Don't return early - continue to update webhook with ALL API data below
                        # Just skip creating a new payment record
                        payment = existing_payment
                        created = False
                    else:
                        # Update existing payment with API-returned amount
                        existing_payment.amount = api_amount  # Update with API amount
                        existing_payment.status = 'completed'
                        existing_payment.verification_status = 'verified'
                        existing_payment.verification_data = verification_data
                        existing_payment.save()
                        payment = existing_payment
                        created = False
                else:
                    # Get or create payment record with API-returned amount
                    payment, created = Payment.objects.get_or_create(
                        tx_ref=webhook.tx_ref,
                        defaults={
                            'loan': webhook.loan,
                            'amount': api_amount,  # Use API amount, not initial webhook amount
                            'payment_method': 'paychangu',
                            'transaction_id': verification_data.get('transaction_id', webhook.tx_ref),
                            'status': 'completed',
                            'verification_status': 'verified',
                            'verification_data': verification_data,
                            'notes': f'PayChangu payment verified - MWK {api_amount:,.2f}'
                        }
                    )
                
                if not created and payment.status == 'completed':
                    logger.warning(f"Payment already processed: {webhook.tx_ref}")
                    # Still ensure loan balance is correct even for existing payments
                    if payment.loan:
                        logger.info(f"Re-verifying loan balance for existing payment {webhook.tx_ref}")
                        self._update_loan_balance(payment.loan, payment.amount, webhook.tx_ref)
                    # Don't return - continue to update webhook with API data below
                
                # Update payment if it was created as pending
                if not created and payment.status != 'completed':
                    payment.status = 'completed'
                    payment.verification_status = 'verified'
                    payment.verification_data = verification_data
                    payment.save(update_fields=['status', 'verification_status', 'verification_data'])
                
                # CRITICAL: Update loan balance - ALWAYS to ensure correctness
                loan = webhook.loan
                if not loan:
                    logger.error(f"❌ No loan found for webhook {webhook.tx_ref}")
                    return False
                
                logger.info(f"🔄 Clearing balance for Loan #{loan.id}...")
                
                # Capture previous balance before updating
                previous_balance = loan.remaining_balance
                
                # Check if this exact transaction already affected the loan balance
                # Only check for exact tx_ref matches, not partial matches which cause false positives
                duplicate_loan_payment = Payment.objects.filter(
                    loan=loan,
                    tx_ref=webhook.tx_ref,
                    status='completed'
                ).exclude(id=payment.id).exists()
                
                if not duplicate_loan_payment:
                    # New payment - clear balance with API-returned amount
                    logger.info(f"💳 Processing new payment of MWK {api_amount:,.2f} (from PayChangu API)")
                    self._update_loan_balance(loan, api_amount, webhook.tx_ref)
                    logger.info(f"✅ Loan balance cleared for Loan #{loan.id}")
                else:
                    # Duplicate payment - recalculate to ensure accuracy (no double-counting)
                    logger.warning(f"⚠️ Duplicate payment detected for {webhook.tx_ref}, recalculating balance")
                    self._update_loan_balance(loan, Decimal('0'), webhook.tx_ref)
                
                # Capture new balance after updating
                new_balance = loan.remaining_balance
                
                # Update webhook with ALL PayChangu API response data
                webhook.amount = api_amount  # CRITICAL: use API amount from PayChangu
                webhook.currency = verification_data.get('currency', 'MWK')
                webhook.status = verification_data.get('status', 'success')
                
                # Payment method and channel details
                authorization = verification_data.get('authorization') or payment_data.get('authorization', {})
                if authorization:
                    webhook.payment_channel = authorization.get('channel')
                    webhook.card_number = authorization.get('card_number')
                    webhook.card_expiry = authorization.get('expiry')
                    webhook.card_brand = authorization.get('brand')
                
                # Gateway and transaction details
                webhook.payment_type = payment_data.get('type')
                webhook.mode = payment_data.get('mode')
                webhook.reference = payment_data.get('reference')
                webhook.attempts = payment_data.get('number_of_attempts', 0)
                webhook.fees = Decimal(str(payment_data.get('charges', 0)))
                
                # Customer information
                customer = payment_data.get('customer', {})
                if customer:
                    webhook.customer_email = customer.get('email')
                    webhook.customer_first_name = customer.get('first_name')
                    webhook.customer_last_name = customer.get('last_name')
                
                # Event and metadata
                webhook.event_type = payment_data.get('event_type', 'payment.completed')
                webhook.metadata = payment_data.get('meta')
                webhook.logs = payment_data.get('logs', [])
                
                # Timestamps from gateway
                from django.utils.dateparse import parse_datetime
                if payment_data.get('created_at'):
                    try:
                        webhook.created_at_gateway = parse_datetime(payment_data['created_at'])
                    except Exception as e:
                        logger.warning(f"Could not parse created_at: {e}")
                if payment_data.get('updated_at'):
                    try:
                        webhook.updated_at_gateway = parse_datetime(payment_data['updated_at'])
                    except Exception as e:
                        logger.warning(f"Could not parse updated_at: {e}")
                if authorization and authorization.get('completed_at'):
                    try:
                        webhook.completed_at = parse_datetime(authorization['completed_at'])
                    except Exception as e:
                        logger.warning(f"Could not parse completed_at: {e}")
                        webhook.completed_at = timezone.now()
                else:
                    webhook.completed_at = timezone.now()
                
                # Mark webhook as processed and verified
                webhook.processed = True
                webhook.is_verified = True
                webhook.verified_at = timezone.now()
                webhook.verification_status = 'verified'
                webhook.verification_data = verification_data
                webhook.processing_errors = None
                
                # Save webhook with ALL API data
                webhook.save()
                logger.info(f"✓ Saved all PayChangu API data to webhook")
                
                # Log successful payment processing
                PaymentAudit.objects.create(
                    payment=payment,
                    webhook=webhook,
                    action='payment_processed',
                    amount=api_amount,
                    new_status='completed',
                    previous_balance=previous_balance,
                    new_balance=new_balance,
                    transaction_reference=webhook.tx_ref,
                    details=f"Payment successfully processed and loan balance updated",
                    metadata={
                        'api_amount': float(api_amount),
                        'loan_id': loan.id,
                        'webhook_id': webhook.pk,
                        'payment_created': created,
                        'verification_source': 'paychangu_api',
                        'balance_change': float(new_balance - previous_balance)
                    }
                )
                
                log_payment_activity(
                    payment=payment,
                    action="processed_successfully",
                    description=f"Payment processed successfully for loan #{loan.id}",
                    metadata={
                        'amount': float(api_amount),
                        'loan_id': loan.id,
                        'tx_ref': webhook.tx_ref,
                        'payment_created': created,
                        'loan_balance_updated': True
                    }
                )
                
                logger.info("="*70)
                logger.info(f"✅ PAYMENT PROCESSED SUCCESSFULLY: {webhook.tx_ref}")
                logger.info(f"   Payment Status: completed")
                logger.info(f"   Webhook Status: verified")
                logger.info(f"   Loan #{loan.id} Balance: Cleared")
                logger.info("="*70)
                return True
                
        except Exception as e:
            logger.error("="*70)
            logger.error(f"❌ ERROR PROCESSING PAYMENT: {webhook.tx_ref}")
            logger.error(f"   Error: {str(e)}")
            import traceback
            logger.error(f"   Traceback:\n{traceback.format_exc()}")
            logger.error("="*70)
            
            # Log payment processing failure
            try:
                PaymentAudit.objects.create(
                    webhook=webhook,
                    action='payment_processing_failed',
                    amount=webhook.amount,
                    transaction_reference=webhook.tx_ref,
                    details=f"Payment processing failed: {str(e)}",
                    metadata={
                        'error': str(e),
                        'error_type': type(e).__name__,
                        'webhook_id': webhook.pk,
                        'loan_id': webhook.loan.id if webhook.loan else None
                    }
                )
                
                log_activity(
                    action="payment.processing_failed",
                    description=f"Payment processing failed for tx_ref: {webhook.tx_ref}",
                    metadata={
                        'tx_ref': webhook.tx_ref,
                        'error': str(e),
                        'error_type': type(e).__name__,
                        'webhook_id': webhook.pk
                    }
                )
            except Exception as log_error:
                logger.error(f"Failed to log payment processing error: {log_error}")
            
            webhook.processing_errors = str(e)
            try:
                webhook.save()
            except Exception as save_error:
                logger.error(f"Failed to save webhook error: {save_error}")
            return False
    
    def _update_loan_balance(self, loan: Loan, payment_amount: Decimal, tx_ref: str):
        """Recalculate loan balance and status from all completed payments.

        Args:
            loan: Loan instance
            payment_amount: Amount paid in this transaction (kept for logging)
            tx_ref: Transaction reference for logging
        """
        try:
            if not loan:
                logger.error(f"❌ Cannot update balance - loan is None")
                raise ValueError("Loan cannot be None")
            
            logger.info(f"💰 Updating balance for Loan #{loan.id}...")
            
            # Use total_amount_to_repay if set, otherwise use base amount
            total_to_repay = loan.total_amount_to_repay or loan.amount
            
            # Ensure total_to_repay is a Decimal and positive
            if total_to_repay is None or total_to_repay <= Decimal('0'):
                logger.warning(f"Loan {loan.id} has invalid total_to_repay: {total_to_repay}, using base amount")
                total_to_repay = loan.amount

            # Recalculate total paid from all completed payments for this loan
            total_paid = Payment.objects.filter(
                loan=loan,
                status='completed'
            ).aggregate(total=Sum('amount'))['total'] or Decimal('0')

            old_amount_paid = loan.amount_paid
            old_balance = loan.remaining_balance
            old_status = loan.status
            
            # Update amount paid and remaining balance based on actual payments
            loan.amount_paid = total_paid
            loan.remaining_balance = max(Decimal('0'), total_to_repay - total_paid)

            # Update loan status based on amount paid and remaining balance
            if loan.remaining_balance <= Decimal('0') and total_paid >= total_to_repay:
                # FULLY PAID - All amount cleared
                loan.status = 'paid'
                loan.closed_at = timezone.now()
                loan.payment_status = 'completed'
                logger.info(f"✅ Loan {loan.id} marked as PAID (Fully cleared)")
                logger.info(f"   Total paid: MWK {total_paid:,.2f} / MWK {total_to_repay:,.2f} (100%)")
                
                # Create notification for loan completion
                Notification.objects.create(
                    user=loan.user,
                    message=f'Congratulations! Your loan #{loan.id} has been fully paid off. Total amount paid: MWK {total_paid:.2f} (including all principal, interest, and penalties).',
                    type='loan_completed'
                )
            elif total_paid > Decimal('0') and total_paid < total_to_repay:
                # PARTIALLY PAID - Some amount paid, still has balance
                # Only change status to 'active' if current status is 'approved'
                if old_status == 'approved':
                    loan.status = 'active'
                    logger.info(f"💰 Loan {loan.id} status changed from APPROVED to ACTIVE (Partially paid)")
                    
                    # Send disbursement notification
                    Notification.objects.create(
                        user=loan.user,
                        message=f'Great news! Your approved loan #{loan.id} for MWK {loan.amount:,.2f} has been disbursed. You can now access your loan funds. Total repayment due: MWK {loan.total_repayment_due:,.2f}.',
                        type='loan_disbursed'
                    )
                else:
                    logger.info(f"💰 Loan {loan.id} status remains {old_status} (Partially paid, status not changed)")
                loan.payment_status = 'partial'
                paid_percentage = (total_paid / total_to_repay * 100) if total_to_repay > 0 else 0
                logger.info(f"   Paid: MWK {total_paid:,.2f} / MWK {total_to_repay:,.2f} ({paid_percentage:.1f}%)")
                logger.info(f"   Remaining balance: MWK {loan.remaining_balance:,.2f}")
            elif total_paid == Decimal('0'):
                # NO PAYMENT YET - Keep original status
                logger.info(f"ℹ️ Loan {loan.id} status unchanged (No payments yet)")
            
            # Log status change if it occurred
            if old_status != loan.status:
                logger.info(f"📊 Status changed: {old_status} → {loan.status}")

            # Track payment transaction reference if not already set
            if not loan.payment_transaction_id:
                loan.payment_transaction_id = tx_ref

            loan.save(update_fields=['amount_paid', 'remaining_balance', 'status', 'payment_status', 
                                      'closed_at', 'payment_transaction_id'])

            # Log with clear visual indicators
            logger.info("="*70)
            logger.info(
                f"✓ LOAN BALANCE UPDATED - Loan #{loan.id}\n"
                f"  Payment Amount: MWK {payment_amount:,.2f}\n"
                f"  Previous Paid: MWK {old_amount_paid:,.2f} → New Paid: MWK {loan.amount_paid:,.2f}\n"
                f"  Previous Balance: MWK {old_balance:,.2f} → New Balance: MWK {loan.remaining_balance:,.2f}\n"
                f"  Loan Status: {loan.status}\n"
                f"  Total to Repay: MWK {total_to_repay:,.2f}\n"
                f"  Transaction: {tx_ref}"
            )
            logger.info("="*70)
            
            # Send payment received notification
            Notification.objects.create(
                user=loan.user,
                message=f'Payment received! MWK {payment_amount:,.2f} has been applied to your loan #{loan.id}. Remaining balance: MWK {loan.remaining_balance:,.2f}.',
                type='payment_received'
            )

        except Exception as e:
            logger.error(f"Error updating loan balance for loan {loan.id}: {str(e)}")
            import traceback
            logger.error(f"Traceback: {traceback.format_exc()}")
            raise
    
    def verify_and_process_payment(self, tx_ref: str, max_retries: int = 5, force_reverify: bool = False, force_complete: bool = False) -> Tuple[bool, str]:
        """
        INSTANT AUTOMATED VERIFICATION AND BALANCE CLEARING SYSTEM
        
        Process Flow:
        1. Capture Tx Ref from payment/webhook
        2. Check database for duplicates (prevent double-processing)
        3. Verify with PayChangu API to confirm transaction success
        4. Get amount from PayChangu feedback
        5. Clear loan balance immediately using confirmed amount
        6. Retry up to 5 times if verification/clearing fails
        
        Args:
            tx_ref: Transaction reference captured from payment
            max_retries: Maximum retry attempts (default: 5)
            force_reverify: Force re-verification even if already verified
            
        Returns:
            Tuple of (success: bool, message: str)
        """
        try:
            logger.info(f"📌 STEP 1: Tx Ref Captured: {tx_ref}")
            
            # Find webhook record
            webhook = PaymentWebhook.objects.filter(tx_ref=tx_ref).first()
            if not webhook:
                logger.error(f"❌ Webhook record not found for tx_ref: {tx_ref}")
                return False, f"Webhook record not found for tx_ref: {tx_ref}"
            
            logger.info(f"📌 STEP 2: Checking database for duplicates...")
            
            # Check if already processed and verified in database (DUPLICATE CHECK)
            if not force_reverify:
                # Check webhook verification status
                if webhook.processed and webhook.is_verified:
                    logger.info(f"✓ Payment already verified in webhook: {tx_ref}")
                    # Even if already verified, ensure balance is cleared
                    existing_payment = Payment.objects.filter(tx_ref=tx_ref, status='completed').first()
                    if existing_payment and existing_payment.loan:
                        logger.info(f"🔄 Re-verifying loan balance for {tx_ref}")
                        self._update_loan_balance(existing_payment.loan, existing_payment.amount, tx_ref)
                    return True, "Payment already processed and verified"
                
                # Check if payment record exists and is completed (DUPLICATE CHECK)
                existing_payment = Payment.objects.filter(
                    tx_ref=tx_ref,
                    status='completed',
                    verification_status='verified'
                ).first()
                
                if existing_payment:
                    logger.info(f"✓ Database check: Payment already verified: {tx_ref}")
                    # Update webhook to match payment status - MUST mark as completed
                    if not webhook.processed:
                        webhook.processed = True
                        webhook.is_verified = True
                        webhook.verification_status = 'verified'
                        webhook.verified_at = timezone.now()
                        webhook.status = 'successful'
                        webhook.event_type = 'payment.completed'
                        webhook.completed_at = timezone.now()
                        webhook.save()
                        logger.info(f"✓ Updated webhook to completed status")
                    
                    logger.info(f"📌 STEP 3: Ensuring loan balance is cleared...")
                    # CRITICAL: Always ensure loan balance is cleared for verified payments
                    if existing_payment.loan and existing_payment.amount > 0:
                        # Check if loan balance reflects this payment
                        total_payments = Payment.objects.filter(
                            loan=existing_payment.loan,
                            status='completed'
                        ).aggregate(total=models.Sum('amount'))['total'] or Decimal('0')
                        
                        if existing_payment.loan.amount_paid < total_payments:
                            logger.warning(f"⚠️ Loan balance out of sync for {tx_ref}, clearing now...")
                            self._update_loan_balance(existing_payment.loan, total_payments - existing_payment.loan.amount_paid, tx_ref)
                        else:
                            logger.info(f"✓ Loan balance already cleared correctly")
                    
                    return True, "Payment verified and loan balance cleared"
                
                # Check if loan balance was already updated by this transaction
                if webhook.loan:
                    existing_loan_payment = Payment.objects.filter(
                        loan=webhook.loan,
                        transaction_id__icontains=tx_ref,
                        status='completed'
                    ).first()
                    
                    if existing_loan_payment:
                        logger.info(f"Loan payment already processed: {tx_ref}")
                        # Sync webhook status
                        if not webhook.processed:
                            webhook.processed = True
                            webhook.is_verified = True
                            webhook.verification_status = 'verified'
                            webhook.verified_at = timezone.now()
                            webhook.save()
                        return True, "Loan payment already processed"
            
            # Update verification attempt count
            webhook.verification_attempts += 1
            webhook.last_verification_attempt = timezone.now()
            webhook.verification_status = 'verifying'
            webhook.save(update_fields=['verification_attempts', 'last_verification_attempt', 'verification_status'])
            
            logger.info(f"📌 STEP 3: Verifying with PayChangu (Attempt {webhook.verification_attempts}/{max_retries})...")
            
            # Add exponential backoff delay for retries (but skip for first 2 attempts for speed)
            if webhook.verification_attempts > 2:
                delay = self._calculate_retry_delay(webhook.verification_attempts - 3)
                logger.info(f"⏱️ Waiting {delay:.2f}s before retry attempt {webhook.verification_attempts}")
                time.sleep(delay)
            elif webhook.verification_attempts == 2:
                # Minimal delay for second attempt
                time.sleep(0.5)
            
            # Verify payment with PayChangu API - Get confirmation and amount
            logger.info(f"🔍 Calling PayChangu API to verify transaction...")
            success, verification_data = self.verify_payment(tx_ref, webhook.verification_attempts - 1, force_api_call=force_reverify)
            
            if success:
                logger.info(f"✅ PayChangu verification SUCCESS for {tx_ref}")
                
                # Check API response status from PayChangu feedback
                api_status = verification_data.get('status', '').lower()
                api_amount = verification_data.get('amount', 0)
                
                logger.info(f"📌 STEP 4: PayChangu Feedback - Status: {api_status}, Amount: {api_amount}")
                
                if api_status not in ['successful', 'completed', 'success']:
                    webhook.verification_status = 'api_not_successful'
                    webhook.verification_data = verification_data
                    webhook.save(update_fields=['verification_status', 'verification_data'])
                    logger.warning(f"⚠️ PayChangu shows payment not successful: {api_status}")
                    return False, f"PayChangu API shows payment status: {api_status}"
                
                logger.info(f"📌 STEP 5: Processing verified payment and clearing loan balance INSTANTLY...")
                
                # Process the verified payment - This clears the balance using PayChangu amount
                if self.process_verified_payment(webhook, verification_data):
                    logger.info(f"✅ SUCCESS: Payment verified and loan balance cleared for {tx_ref}")
                    return True, "Payment verified and loan balance cleared successfully"
                else:
                    logger.error(f"❌ Balance clearing failed for {tx_ref}")
                    # Even if processing failed, check if we should retry
                    if webhook.verification_attempts < max_retries:
                        logger.warning(f"🔄 Will retry clearing (attempt {webhook.verification_attempts}/{max_retries})")
                        return False, f"Balance clearing failed, will retry (attempt {webhook.verification_attempts}/{max_retries})"
                    return False, "Payment verified but balance clearing failed after max retries"
            else:
                # Handle verification failure
                logger.error(f"❌ PayChangu verification FAILED for {tx_ref}")
                webhook.verification_status = 'verification_failed'
                webhook.verification_data = verification_data
                error_msg = verification_data.get('error', 'Unknown error')
                
                # Check if we should retry (up to 5 times for uncleared loans)
                if webhook.verification_attempts < max_retries:
                    # Check if error is retryable
                    is_permanent_failure = any(term in error_msg.lower() for term in 
                                              ['not found', 'invalid', 'cancelled', 'expired'])
                    
                    if is_permanent_failure:
                        webhook.verification_status = 'permanently_failed'
                        webhook.processing_errors = f"Permanent failure: {error_msg}"
                        webhook.save(update_fields=['verification_status', 'processing_errors', 'verification_data'])
                        logger.error(f"❌ PERMANENT FAILURE: {error_msg}")
                        return False, f"Permanent verification failure: {error_msg}"
                    
                    # RETRY LOGIC: Especially for uncleared loans where PayChangu confirms payment
                    webhook.save(update_fields=['verification_status', 'verification_data'])
                    logger.warning(f"🔄 RETRY {webhook.verification_attempts}/{max_retries}: Verification failed but will retry - {error_msg}")
                    logger.info(f"⚠️ Loan still uncleared, scheduling automatic retry...")
                    return False, f"Verification failed, will retry (attempt {webhook.verification_attempts}/{max_retries})"
                else:
                    webhook.verification_status = 'max_attempts_reached'
                    webhook.processing_errors = f"Max {max_retries} attempts reached: {error_msg}"
                    webhook.save(update_fields=['verification_status', 'processing_errors', 'verification_data'])
                    logger.error(f"❌ MAX RETRIES REACHED: Failed to verify/clear after {max_retries} attempts")
                    return False, f"Verification/clearing failed after {max_retries} retry attempts"
        
        except Exception as e:
            logger.error(f"Error in verify_and_process_payment for {tx_ref}: {str(e)}")
            return False, f"Processing error: {str(e)}"
    
    def background_verify_payments(self, hours_back: int = 24) -> Dict[str, Any]:
        """
        Background task to verify pending payments with smart filtering.
        
        Args:
            hours_back: How many hours back to check for unverified payments
            
        Returns:
            Dict with processing statistics
        """
        cutoff_time = timezone.now() - timezone.timedelta(hours=hours_back)
        
        # Find unverified payments that need processing with smart filtering
        unverified_webhooks = PaymentWebhook.objects.filter(
            created_at__gte=cutoff_time,
            verification_attempts__lt=5  # Max 5 attempts
        ).filter(
            # Only process if not already fully verified
            models.Q(processed=False) | 
            models.Q(is_verified=False) |
            models.Q(verification_status__in=['pending', 'verification_failed', 'verifying'])
        ).exclude(
            # Exclude definitely failed cases
            verification_status__in=['max_attempts_reached', 'permanently_failed']
        ).exclude(
            # Exclude cancelled payments
            status__in=['failed', 'cancelled', 'expired']
        ).select_related('loan').order_by('created_at')
        
        # Additional filter: exclude webhooks that have corresponding completed payments
        verified_tx_refs = Payment.objects.filter(
            status='completed',
            verification_status='verified'
        ).values_list('tx_ref', flat=True)
        
        unverified_webhooks = unverified_webhooks.exclude(
            tx_ref__in=verified_tx_refs
        )
        
        results = {
            'total_checked': 0,
            'verified': 0,
            'failed': 0,
            'already_verified': 0,
            'errors': []
        }
        
        logger.info(f"Found {unverified_webhooks.count()} webhooks to verify")
        
        for webhook in unverified_webhooks[:20]:  # Process max 20 at a time
            results['total_checked'] += 1
            
            try:
                success, message = self.verify_and_process_payment(webhook.tx_ref)
                if success:
                    if "already" in message.lower():
                        results['already_verified'] += 1
                    else:
                        results['verified'] += 1
                    logger.info(f"Background verification successful: {webhook.tx_ref}")
                else:
                    results['failed'] += 1
                    logger.warning(f"Background verification failed: {webhook.tx_ref} - {message}")
                    
            except Exception as e:
                results['failed'] += 1
                error_msg = f"{webhook.tx_ref}: {str(e)}"
                results['errors'].append(error_msg)
                logger.error(f"Error in background verification for {webhook.tx_ref}: {str(e)}")
                
                # Mark webhook with error for investigation
                try:
                    webhook.processing_errors = str(e)
                    webhook.save(update_fields=['processing_errors'])
                except Exception as save_error:
                    logger.error(f"Failed to save error for webhook {webhook.tx_ref}: {save_error}")
            
            # Minimal delay between processing to avoid overwhelming the API
            time.sleep(0.1)
        
        logger.info(f"Background payment verification completed: {results}")
        return results
    
    def get_payment_status(self, tx_ref: str) -> Dict[str, Any]:
        """
        Get current payment status for a transaction reference.
        
        Args:
            tx_ref: Transaction reference
            
        Returns:
            Dict with payment status information
        """
        try:
            webhook = PaymentWebhook.objects.filter(tx_ref=tx_ref).first()
            payment = Payment.objects.filter(tx_ref=tx_ref).first()
            
            if not webhook:
                return {'status': 'not_found', 'message': 'Payment record not found'}
            
            return {
                'status': webhook.verification_status,
                'processed': webhook.processed,
                'verified': webhook.is_verified,
                'attempts': webhook.verification_attempts,
                'last_attempt': webhook.last_verification_attempt,
                'payment_status': payment.status if payment else None,
                'loan_id': webhook.loan.id if webhook.loan else None,
                'amount': float(webhook.amount),
                'created_at': webhook.created_at
            }
            
        except Exception as e:
            logger.error(f"Error getting payment status for {tx_ref}: {str(e)}")
            return {'status': 'error', 'message': str(e)}
    
    def sync_webhook_with_payment(self, tx_ref: str) -> Dict[str, Any]:
        """
        Sync webhook status with payment status.
        If payment is completed but webhook still shows pending, update webhook.
        
        Args:
            tx_ref: Transaction reference
            
        Returns:
            Dict with sync results
        """
        try:
            webhook = PaymentWebhook.objects.filter(tx_ref=tx_ref).first()
            payment = Payment.objects.filter(tx_ref=tx_ref).first()
            
            if not webhook or not payment:
                return {'success': False, 'message': 'Webhook or payment not found'}
            
            # If payment is completed but webhook is not processed
            if payment.status == 'completed' and not webhook.processed:
                webhook.processed = True
                webhook.is_verified = True
                webhook.verification_status = 'verified'
                webhook.verified_at = timezone.now()
                webhook.status = 'successful'
                webhook.event_type = 'payment.completed'
                webhook.completed_at = timezone.now()
                webhook.save()
                
                # Also ensure loan balance is cleared
                if payment.loan:
                    self._update_loan_balance(payment.loan, payment.amount, tx_ref)
                
                logger.info(f"✅ Synced webhook {tx_ref} to match completed payment")
                return {'success': True, 'message': 'Webhook synced with payment status'}
            
            return {'success': True, 'message': 'Webhook already in sync'}
            
        except Exception as e:
            logger.error(f"Error syncing webhook {tx_ref}: {str(e)}")
            return {'success': False, 'message': str(e)}
    
    def check_and_fix_duplicates(self, tx_ref: str = None) -> Dict[str, Any]:
        """
        Check for and fix duplicate payment records.
        
        Args:
            tx_ref: Specific transaction reference to check, or None for all
            
        Returns:
            Dict with cleanup results
        """
        try:
            results = {
                'duplicates_found': 0,
                'duplicates_fixed': 0,
                'errors': []
            }
            
            if tx_ref:
                # Check specific transaction
                webhooks = PaymentWebhook.objects.filter(tx_ref=tx_ref)
                payments = Payment.objects.filter(tx_ref=tx_ref)
            else:
                # Find all potential duplicates
                from django.db.models import Count
                
                duplicate_tx_refs = PaymentWebhook.objects.values('tx_ref').annotate(
                    count=Count('tx_ref')
                ).filter(count__gt=1).values_list('tx_ref', flat=True)
                
                webhooks = PaymentWebhook.objects.filter(tx_ref__in=duplicate_tx_refs)
                payments = Payment.objects.filter(tx_ref__in=duplicate_tx_refs)
            
            # Group by tx_ref
            webhook_groups = {}
            for webhook in webhooks:
                if webhook.tx_ref not in webhook_groups:
                    webhook_groups[webhook.tx_ref] = []
                webhook_groups[webhook.tx_ref].append(webhook)
            
            for tx_ref_key, webhook_list in webhook_groups.items():
                if len(webhook_list) > 1:
                    results['duplicates_found'] += 1
                    
                    # Keep the most complete/recent webhook
                    best_webhook = max(webhook_list, key=lambda w: (
                        w.processed,
                        w.is_verified,
                        w.verification_attempts,
                        w.created_at
                    ))
                    
                    # Remove duplicates
                    for webhook in webhook_list:
                        if webhook.id != best_webhook.id:
                            webhook.delete()
                    
                    results['duplicates_fixed'] += 1
            
            logger.info(f"Duplicate check completed: {results}")
            return results
            
        except Exception as e:
            logger.error(f"Error checking duplicates: {str(e)}")
            return {'status': 'error', 'message': str(e)}


# Singleton instance for easy access
paychangu_service = PayChanguService()