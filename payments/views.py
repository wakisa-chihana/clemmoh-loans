from django.shortcuts import render, get_object_or_404, redirect
from django.http import JsonResponse, HttpResponse
from django.contrib.auth.decorators import login_required
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django.conf import settings
from django.utils import timezone
from django.db import transaction
from loans.models import Loan
from .models import Payment, PaymentWebhook
from .services import paychangu_service
from .tasks import verify_payment_task
from decimal import Decimal
import json
import hashlib
import hmac
import uuid
import logging

logger = logging.getLogger(__name__)


def log_payment_activity(user, action, payment=None, loan=None, details=None):
    """Log payment-related activities for audit purposes."""
    try:
        log_data = {
            'user_id': user.id if user else None,
            'action': action,
            'payment_id': payment.id if payment else None,
            'loan_id': loan.id if loan else None,
            'details': details or {},
            'timestamp': timezone.now().isoformat()
        }
        logger.info(f"Payment activity: {log_data}")
    except Exception as e:
        logger.warning(f"Failed to log payment activity: {e}")


@login_required
def payments_page(request):
    """Render the payments page where users can select loans to pay."""
    if request.user.is_staff or request.user.is_superuser:
        return redirect('/system-admin/payments/')
    
    # Check if a specific loan_id is provided to pre-select
    preselected_loan = None
    loan_id = request.GET.get('loan_id')
    
    if loan_id:
        try:
            # Validate that the loan exists and belongs to the user
            loan = Loan.objects.get(
                id=loan_id, 
                user=request.user,
                status__in=['approved', 'active', 'overdue']  # Allow payment for approved, active, or overdue loans
            )
            preselected_loan = {
                'id': loan.id,  # type: ignore[attr-defined]
                'application_id': loan.application_id or f'LOAN-{loan.id}',  # type: ignore[attr-defined]
                'amount': float(loan.amount),
                'remaining_balance': float(loan.remaining_balance),
                'weekly_payment': float(loan.weekly_payment) if loan.weekly_payment else 0,
                'status': loan.status,
                'due_date': loan.due_date.isoformat() if loan.due_date else None,
                'applied_at': loan.applied_at.isoformat() if loan.applied_at else None,
                'branch_name': loan.branch.branch_name if loan.branch else 'Not Assigned',
                'loan_purpose': loan.loan_purpose or 'General',
            }
        except (Loan.DoesNotExist, ValueError):
            # Invalid loan_id, just ignore and show normal page
            pass
    
    context = {
        'preselected_loan': preselected_loan,
    }
    
    return render(request, 'systems_users/payments.html', context)


@login_required
def admin_payments(request):
    """Admin payments page - view all payments made by all users"""
    if not request.user.is_staff:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("You don't have permission to access this page.")
    
    context = {
        'page_title': 'Payments Management',
        'breadcrumb': 'Payments'
    }
    return render(request, 'systems_admins/payments.html', context)


def api_health_check(request):
    """Health check endpoint to verify dev tunnel connectivity."""
    external_domain = getattr(settings, 'EXTERNAL_DOMAIN', 'localhost')
    use_https = getattr(settings, 'USE_HTTPS', False)
    
    # Build expected URLs
    base_url = f"https://{external_domain}" if use_https else f"http://{external_domain}"
    webhook_url = f"{base_url}/payments/webhook/"
    
    return JsonResponse({
        'status': 'ok',
        'timestamp': timezone.now().isoformat(),
        'external_domain': external_domain,
        'use_https': use_https,
        'debug': settings.DEBUG,
        'webhook_url': webhook_url,
        'paychangu_config': {
            'public_key': getattr(settings, 'PAYCHANGU_PUBLIC_KEY', 'not-set'),
            'max_verification_attempts': 5,
        },
        'allowed_hosts': settings.ALLOWED_HOSTS,
        'csrf_trusted_origins': getattr(settings, 'CSRF_TRUSTED_ORIGINS', [])
    })


@login_required
def api_user_loans(request):
    """API endpoint to get user's loans that can be paid."""
    user = request.user
    
    from django.core.paginator import Paginator
    
    page = int(request.GET.get('page', 1))
    per_page = int(request.GET.get('per_page', 20))
    
    # Get loans that are approved, active, or overdue and have remaining balance
    loans_qs = Loan.objects.filter(
        user=user,
        status__in=['approved', 'active', 'overdue'],
        remaining_balance__gt=0
    ).select_related('branch').order_by('-applied_at')
    
    paginator = Paginator(loans_qs, per_page)
    page_obj = paginator.get_page(page)
    
    loans_data = []
    for loan in page_obj:
        loans_data.append({
            'id': loan.id,
            'application_id': loan.application_id or f'LOAN-{loan.id}',
            'amount': float(loan.amount),
            'remaining_balance': float(loan.remaining_balance),
            'weekly_payment': float(loan.weekly_payment) if loan.weekly_payment else 0,
            'status': loan.status,
            'due_date': loan.due_date.isoformat() if loan.due_date else None,
            'applied_at': loan.applied_at.isoformat() if loan.applied_at else None,
            'branch_name': loan.branch.branch_name if loan.branch else 'Not Assigned',
            'loan_purpose': loan.loan_purpose or 'General',
        })
    
    return JsonResponse({
        'success': True,
        'loans': loans_data,
        'pagination': {
            'current_page': page_obj.number,
            'total_pages': paginator.num_pages,
            'has_next': page_obj.has_next(),
            'has_previous': page_obj.has_previous(),
            'total_count': paginator.count,
        }
    })


@login_required
@require_http_methods(["POST"])
def api_initiate_payment(request):
    """API endpoint to initiate payment with PayChangu."""
    try:
        data = json.loads(request.body)
        loan_id = data.get('loan_id')
        amount = Decimal(str(data.get('amount', 0)))
        
        # Validate loan
        loan = get_object_or_404(Loan, id=loan_id, user=request.user)
        
        if loan.status not in ['approved', 'active', 'overdue']:
            return JsonResponse({
                'success': False,
                'error': 'Only approved, active, or overdue loans can be paid. This loan is not in a payable state.'
            }, status=400)
        
        if amount <= 0:
            return JsonResponse({
                'success': False,
                'error': 'Invalid payment amount'
            }, status=400)
        
        if amount > loan.remaining_balance:
            return JsonResponse({
                'success': False,
                'error': f'Payment amount (MWK {amount:,.2f}) cannot exceed remaining balance of MWK {loan.remaining_balance:,.2f}'
            }, status=400)
        
        # Check if loan is already fully paid
        if loan.remaining_balance <= 0:
            return JsonResponse({
                'success': False,
                'error': 'This loan has already been fully paid'
            }, status=400)
        
        # Generate transaction reference with loan ID
        tx_ref = f'LOAN{loan_id}_{uuid.uuid4().hex[:8]}_{int(timezone.now().timestamp())}'
        
        # Create payment webhook record
        webhook = PaymentWebhook.objects.create(
            loan=loan,
            tx_ref=tx_ref,
            amount=amount,
            currency='MWK',
            status='pending',
            customer_email=request.user.email,
            customer_first_name=request.user.first_name,
            customer_last_name=request.user.last_name,
            customer_phone=getattr(request.user, 'phone', ''),
            event_type='payment.initiated',
            payload={'loan_id': loan_id, 'initiated_amount': float(amount)},
            processed=False,
            verification_status='pending',
            verification_attempts=0
        )
        
        # Also create a pending payment record
        Payment.objects.create(
            loan=loan,
            amount=amount,
            payment_method='paychangu',
            transaction_id=tx_ref,
            status='pending',
            verification_status='not_verified',
            tx_ref=tx_ref,
            notes=f'PayChangu payment initiated - {tx_ref}'
        )
        
        # Schedule immediate verification attempts (will handle when payment is actually made)
        try:
            from .tasks import verify_payment_task
            from datetime import timedelta
            
            # Schedule first check after 30 seconds
            verify_payment_task.schedule((tx_ref,), run_at=timezone.now() + timedelta(seconds=30))
            # Schedule backup checks at 2, 5, and 10 minutes
            verify_payment_task.schedule((tx_ref,), run_at=timezone.now() + timedelta(seconds=120))
            verify_payment_task.schedule((tx_ref,), run_at=timezone.now() + timedelta(seconds=300))
            verify_payment_task.schedule((tx_ref,), run_at=timezone.now() + timedelta(seconds=600))
            logger.info(f"Scheduled automatic verification checks for {tx_ref}")
        except Exception as task_error:
            logger.warning(f"Could not schedule verification tasks: {task_error}")
        
        # Build callback and return URLs for external access
        base_url = getattr(settings, 'EXTERNAL_DOMAIN', None)
        use_https = getattr(settings, 'USE_HTTPS', True)
        
        if base_url:
            protocol = 'https' if use_https else 'http'
            callback_url = f'{protocol}://{base_url}/payments/webhook/'
            return_url = f'{protocol}://{base_url}/payments/return/?tx_ref={tx_ref}'
            success_url = f'{protocol}://{base_url}/payments/success/?tx_ref={tx_ref}'
            cancel_url = f'{protocol}://{base_url}/payments/cancel/?tx_ref={tx_ref}'
            logger.info(f"Using external URLs - callback: {callback_url}, return: {return_url}, success: {success_url}, cancel: {cancel_url}")
        else:
            callback_url = request.build_absolute_uri('/payments/webhook/')
            return_url = request.build_absolute_uri(f'/payments/return/?tx_ref={tx_ref}')
            success_url = request.build_absolute_uri(f'/payments/success/?tx_ref={tx_ref}')
            cancel_url = request.build_absolute_uri(f'/payments/cancel/?tx_ref={tx_ref}')
            logger.info(f"Using local URLs - callback: {callback_url}, return: {return_url}, success: {success_url}, cancel: {cancel_url}")
        
        # Log payment configuration for debugging
        payment_config = {
            'public_key': getattr(settings, 'PAYCHANGU_PUBLIC_KEY', 'pub-test-Z2fK1oH31qEvBjtf7FnBhp6CtMZ0vpMW'),
            'tx_ref': tx_ref,
            'amount': float(amount),
            'currency': 'MWK',
            'callback_url': callback_url,
            'return_url': return_url,  # Always redirect here to check status
            'success_url': return_url,  # PayChangu may use this
            'cancel_url': return_url,   # PayChangu may use this
            'redirect_url': return_url, # PayChangu may use this
            'customer': {
                'email': request.user.email or 'user@example.com',
                'first_name': request.user.first_name or 'Customer',
                'last_name': request.user.last_name or 'User',
            },
            'customization': {
                'title': f'Loan Payment - {loan.application_id or loan.id}',  # type: ignore[attr-defined]
                'description': f'Payment for loan {loan.application_id or loan.id}',  # type: ignore[attr-defined]
            },
            'meta': {
                'loan_id': loan_id,
                'user_id': request.user.id,
                'webhook_id': webhook.id  # type: ignore[attr-defined]
            }
        }
        
        logger.info(f"Payment initiated for user {request.user.id}, loan {loan_id}, amount {amount}, tx_ref {tx_ref}")
        
        # Return PayChangu configuration
        return JsonResponse({
            'success': True,
            'payment_config': payment_config
        })
        
    except json.JSONDecodeError as e:
        logger.error(f"Invalid JSON in payment request: {str(e)}")
        return JsonResponse({
            'success': False,
            'error': 'Invalid request format'
        }, status=400)
    except Exception as e:
        import traceback
        error_details = traceback.format_exc()
        logger.error(f"Payment initiation error: {str(e)}")
        logger.error(f"Error traceback: {error_details}")
        
        # Return user-friendly error message
        if 'database' in str(e).lower():
            error_msg = 'Database connection error. Please try again.'
        elif 'network' in str(e).lower() or 'connection' in str(e).lower():
            error_msg = 'Network connection error. Please check your internet connection.'
        elif 'settings' in str(e).lower():
            error_msg = 'Payment system configuration error. Please contact support.'
        else:
            error_msg = f'Payment initiation failed: {str(e)}'
        
        return JsonResponse({
            'success': False,
            'error': error_msg,
            'details': str(e) if settings.DEBUG else None
        }, status=500)


@csrf_exempt
def paychangu_webhook(request):
    """Handle PayChangu webhook notifications."""
    
    # Handle GET requests for testing/debugging and dev tunnel redirects
    if request.method == 'GET':
        tx_ref = request.GET.get('tx_ref')
        
        # If this is a dev tunnel redirect with tx_ref, try to process it
        if tx_ref and tx_ref.startswith('LOAN'):
            logger.info(f"Dev tunnel GET request with tx_ref: {tx_ref}")
            
            # Try to find and process the webhook
            webhook = PaymentWebhook.objects.filter(tx_ref=tx_ref).first()
            if webhook and not webhook.processed:
                try:
                    success, message = paychangu_service.verify_and_process_payment(tx_ref)
                    if success:
                        # Redirect to success page instead of returning HTTP response
                        from django.shortcuts import redirect
                        return redirect(f'/payments/success/?tx_ref={tx_ref}')
                    else:
                        # Redirect to cancel page for failed payments
                        from django.shortcuts import redirect
                        return redirect(f'/payments/cancel/?tx_ref={tx_ref}')
                except Exception as e:
                    logger.error(f"Error processing GET webhook for {tx_ref}: {str(e)}")
                    # Redirect to cancel page on error
                    from django.shortcuts import redirect
                    return redirect(f'/payments/cancel/?tx_ref={tx_ref}')
            elif webhook and webhook.processed:
                # Already processed, redirect based on verification status
                from django.shortcuts import redirect
                if webhook.is_verified and webhook.verification_status == 'verified':
                    return redirect(f'/payments/success/?tx_ref={tx_ref}')
                else:
                    return redirect(f'/payments/cancel/?tx_ref={tx_ref}')
        
        return render(request, 'systems_users/payments/webhook_info.html', {
            'tx_ref': tx_ref,
            'method': 'GET',
            'message': 'This is the PayChangu webhook endpoint. It should be called by PayChangu with POST data.',
            'dev_tunnel_url': getattr(settings, 'EXTERNAL_DOMAIN', 'localhost')
        })
    
    # Handle POST requests (actual webhooks)
    if request.method != 'POST':
        return HttpResponse('Method not allowed. This endpoint only accepts POST requests from PayChangu.', status=405)
    
    try:
        # Parse webhook data
        webhook_data = json.loads(request.body)
        event_type = webhook_data.get('event', 'payment.completed')
        tx_ref = webhook_data.get('tx_ref')
        status = webhook_data.get('status')
        amount = Decimal(str(webhook_data.get('amount', 0)))
        
        # Extract loan ID from tx_ref (format: LOAN{id}_{uuid}_{timestamp})
        loan_id = None
        if tx_ref and tx_ref.startswith('LOAN'):
            try:
                loan_id = tx_ref.split('_')[0][4:]  # Remove 'LOAN' prefix
                logger.info(f"Extracted loan_id: {loan_id} from tx_ref: {tx_ref}")
            except (IndexError, ValueError):
                logger.warning(f"Could not extract loan_id from tx_ref: {tx_ref}")
        
        # Log webhook details for debugging
        logger.info(f"Webhook received - loan_id: {loan_id}, tx_ref: {tx_ref}, status: {status}")
        
        # Find webhook record
        webhook = PaymentWebhook.objects.filter(tx_ref=tx_ref).first()
        if not webhook:
            # If not found by tx_ref, try to find by loan_id and other criteria
            if loan_id:
                webhook = PaymentWebhook.objects.filter(
                    loan_id=loan_id,
                    status='pending'
                ).order_by('-created_at').first()
        
        if not webhook:
            logger.error(f"❌ Webhook record not found for tx_ref: {tx_ref}, loan_id: {loan_id}")
            return HttpResponse('Webhook record not found', status=404)
        
        # CRITICAL: Ensure webhook has loan linked
        if not webhook.loan and loan_id:
            try:
                loan = Loan.objects.get(id=int(loan_id))
                webhook.loan = loan  # type: ignore[attr-defined]
                logger.info(f"✓ Linked webhook to Loan #{loan_id}")
            except (ValueError, Loan.DoesNotExist) as e:
                logger.error(f"❌ Could not link webhook to loan #{loan_id}: {e}")
        
        # Update webhook record with latest gateway data
        webhook.event_type = event_type
        webhook.status = status
        webhook.amount = amount
        webhook.payload = webhook_data
        webhook.completed_at = timezone.now()
        webhook.save()
        
        # Verify webhook has loan before processing
        if not webhook.loan:
            logger.error(f"❌ Webhook has no loan associated - cannot process payment")
            webhook.processing_errors = "No loan associated with webhook"
            webhook.save()
            return HttpResponse('Webhook has no loan - cannot process', status=400)

        # INSTANT AUTOMATED VERIFICATION - No delays, process immediately
        # Capture Tx Ref → Verify with PayChangu → Check DB for duplicates → Clear balance
        try:
            logger.info(f"🚀 INSTANT AUTO-VERIFICATION STARTED for Tx Ref: {tx_ref}")
            
            # For ALL payment notifications, immediately verify and process
            # This runs instantly as an automated background task
            success, message = paychangu_service.verify_and_process_payment(
                tx_ref,
                max_retries=5,  # Will retry up to 5 times if fails
                force_reverify=True,  # Always verify to get fresh PayChangu status
            )
            
            if success:
                logger.info(f"✅ INSTANT VERIFICATION SUCCESS: {tx_ref} - {message}")
            else:
                logger.warning(f"⚠️ INSTANT VERIFICATION NEEDS RETRY: {tx_ref} - {message}")

            if not success:
                logger.warning(f"⚠️ Webhook processing failed for {tx_ref}: {message}")
                webhook.processing_errors = message
                webhook.save(update_fields=['processing_errors'])
                
                # AUTOMATIC RETRY: Schedule up to 5 retry attempts for uncleared loans
                if webhook.verification_attempts < 5 and 'permanent' not in message.lower():
                    try:
                        from .tasks import verify_payment_task
                        from datetime import timedelta
                        
                        # Progressive retry schedule for better success rate
                        retry_delays = [60, 120, 300, 600, 1200]  # 1min, 2min, 5min, 10min, 20min
                        delay = retry_delays[min(webhook.verification_attempts, 4)]
                        
                        # Schedule automatic retry
                        verify_payment_task.schedule((tx_ref,), run_at=timezone.now() + timedelta(seconds=delay))
                        logger.info(f"🔄 AUTO-RETRY SCHEDULED: Attempt {webhook.verification_attempts + 1}/5 in {delay}s for {tx_ref}")
                        logger.info(f"   Reason: Loan uncleared, PayChangu payment needs verification")
                    except Exception as task_error:
                        logger.error(f"Failed to schedule retry task: {task_error}")

        except Exception as e:
            logger.error(f"Error processing webhook for {tx_ref}: {str(e)}")
            import traceback
            logger.error(f"Traceback: {traceback.format_exc()}")
            webhook.processing_errors = str(e)
            webhook.save(update_fields=['processing_errors'])
            # Still acknowledge receipt to PayChangu
        
        return HttpResponse('OK', status=200)
        
    except Exception as e:
        return HttpResponse(f'Webhook error: {str(e)}', status=500)


@login_required
def payment_return(request):
    """Handle return from PayChangu payment gateway and redirect based on actual payment status."""
    tx_ref = request.GET.get('tx_ref')
    
    if not tx_ref:
        logger.warning("Payment return without tx_ref")
        return redirect('/payments/')
    
    # Verify payment status with PayChangu API
    try:
        logger.info(f"Checking payment status on return for: {tx_ref}")
        success, verification_data = paychangu_service.verify_payment(tx_ref, force_api_call=True)
        
        if success:
            api_status = verification_data.get('status', '').lower()
            if api_status in ['successful', 'completed', 'success']:
                logger.info(f"Payment successful, redirecting to success page: {tx_ref}")
                return redirect(f'/payments/success/?tx_ref={tx_ref}')
            else:
                logger.warning(f"Payment not successful ({api_status}), redirecting to payments page: {tx_ref}")
                return redirect('/payments/')
        else:
            logger.warning(f"Payment verification failed on return, redirecting to payments page: {tx_ref}")
            return redirect('/payments/')
            
    except Exception as e:
        logger.error(f"Error checking payment status on return: {tx_ref} - {str(e)}")
        # On error, redirect to payments page
        return redirect('/payments/')


@login_required
def payment_success(request):
    """Payment success page with instant verification trigger."""
    tx_ref = request.GET.get('tx_ref')
    
    if not tx_ref:
        # No transaction reference provided
        return redirect('/payments/')
    
    # ALWAYS verify payment status with PayChangu API before showing success
    try:
        logger.info(f"Verifying payment status with PayChangu API for success page: {tx_ref}")
        success, verification_data = paychangu_service.verify_payment(tx_ref, force_api_call=True)
        
        if not success:
            logger.warning(f"Payment verification failed for success page, redirecting to payments page: {tx_ref}")
            return redirect('/payments/')
        
        # Check if the API response indicates successful payment
        api_status = verification_data.get('status', '').lower()
        if api_status not in ['successful', 'completed', 'success']:
            logger.warning(f"PayChangu API shows payment not successful ({api_status}), redirecting to payments page: {tx_ref}")
            return redirect('/payments/')
        
        logger.info(f"PayChangu API confirmed successful payment: {tx_ref}")
        
    except Exception as e:
        logger.error(f"Error verifying payment on success page: {tx_ref} - {str(e)}")
        # On verification error, redirect to payments page
        return redirect('/payments/')
    
    # Check database records as additional verification
    webhook = PaymentWebhook.objects.filter(tx_ref=tx_ref).first()
    payment = Payment.objects.filter(tx_ref=tx_ref).first()
    
    # If webhook exists and is verified/processed, show success
    if webhook and webhook.processed and webhook.is_verified and webhook.verification_status == 'verified':
        # Payment is verified, show success page
        logger.info(f"✅ Webhook already verified for {tx_ref}")
        # Refresh payment object to get latest status
        payment = Payment.objects.filter(tx_ref=tx_ref).first()
    elif payment and payment.status == 'completed' and payment.verification_status == 'verified':
        # Payment record shows completed, show success
        logger.info(f"✅ Payment already verified in database for {tx_ref}")
        pass  # Continue to render success template
    else:
        # Payment not verified in database, but API says success - process it
        logger.info(f"⚠️ API shows success but database not updated, processing payment immediately: {tx_ref}")
        try:
            process_success, message = paychangu_service.verify_and_process_payment(tx_ref, force_reverify=True, force_complete=True)
            if not process_success:
                logger.warning(f"❌ Failed to process payment despite API success: {tx_ref} - {message}")
                # Don't redirect - still show success page since API confirmed payment
            else:
                logger.info(f"✅ Payment successfully processed: {tx_ref}")
            # Refresh payment object to get latest status after processing
            payment = Payment.objects.filter(tx_ref=tx_ref).first()
        except Exception as e:
            logger.error(f"❌ Error processing payment on success page: {tx_ref} - {str(e)}")
            # Still show success page since API confirmed payment
            import traceback
            logger.error(f"Traceback: {traceback.format_exc()}")
    
    # Extract loan ID from tx_ref if available
    loan = None
    if tx_ref and tx_ref.startswith('LOAN') and request.user:
        try:
            loan_id = tx_ref.split('_')[0][4:]  # Remove 'LOAN' prefix
            loan = Loan.objects.get(id=loan_id, user=request.user)
            # Refresh loan from database to get latest balance after verification
            loan.refresh_from_db()
            logger.info(f"✅ Loaded loan #{loan.id} with balance: {loan.remaining_balance}")
        except (Loan.DoesNotExist, IndexError, ValueError) as e:
            logger.warning(f"Could not load loan: {e}")
            pass
    
    # Ensure payment object is fresh (refresh if already loaded)
    if payment:
        payment.refresh_from_db()
    
    return render(request, 'systems_users/payments/payment_success.html', {
        'tx_ref': tx_ref,
        'loan': loan,
        'payment': payment,  # Pass payment object to template
    })


@login_required
def payment_cancel(request):
    """Payment cancelled page - redirect back to payments page instead of showing cancel page."""
    tx_ref = request.GET.get('tx_ref')
    
    # Check if payment was actually successful despite user cancelling on payment page
    if tx_ref:
        # First check with PayChangu API
        try:
            logger.info(f"Checking if cancelled payment was actually successful: {tx_ref}")
            success, verification_data = paychangu_service.verify_payment(tx_ref, force_api_call=True)
            
            if success:
                api_status = verification_data.get('status', '').lower()
                if api_status in ['successful', 'completed', 'success']:
                    logger.info(f"Payment was actually successful despite cancel redirect, redirecting to success: {tx_ref}")
                    return redirect(f'/payments/success/?tx_ref={tx_ref}')
        except Exception as e:
            logger.warning(f"Error checking payment status on cancel page: {tx_ref} - {str(e)}")
        
        # Also check database records
        webhook = PaymentWebhook.objects.filter(tx_ref=tx_ref).first()
        payment = Payment.objects.filter(tx_ref=tx_ref).first()
        
        # If payment is actually verified in database, redirect to success
        if (webhook and webhook.processed and webhook.is_verified and webhook.verification_status == 'verified') or \
           (payment and payment.status == 'completed' and payment.verification_status == 'verified'):
            logger.info(f"Payment verified in database despite cancel redirect, redirecting to success: {tx_ref}")
            return redirect(f'/payments/success/?tx_ref={tx_ref}')
    
    # Payment was actually cancelled - redirect back to payments page instead of showing cancel page
    logger.info(f"Payment cancelled, redirecting back to payments page: {tx_ref}")
    return redirect('/payments/')


@login_required
def payment_receipt(request, payment_id):
    """Generate and display payment receipt for a specific payment."""
    try:
        # Get the payment and ensure it belongs to the current user
        payment = Payment.objects.select_related('loan').get(
            id=payment_id,
            loan__user=request.user
        )
        
        # Only show receipts for completed payments
        if payment.status not in ['completed', 'successful']:
            return redirect('/users/history/')
            
        return render(request, 'systems_users/payments/payment_success.html', {
            'payment': payment,
            'loan': payment.loan,
            'user': request.user,
            'tx_ref': payment.tx_ref,
        })
        
    except Payment.DoesNotExist:
        # Payment doesn't exist or doesn't belong to user
        return redirect('/users/history/')
    except Exception as e:
        logger.error(f"Error generating receipt for payment {payment_id}: {str(e)}")
        return redirect('/users/history/')








@login_required
@require_http_methods(["GET"])
def api_user_payment_history(request):
    """API endpoint to get user's payment history."""
    try:
        from django.core.paginator import Paginator
        
        user = request.user
        
        page = int(request.GET.get('page', 1))
        per_page = int(request.GET.get('per_page', 20))
        
        # Get all payments for user's loans
        payments_qs = Payment.objects.filter(
            loan__user=user
        ).select_related('loan').order_by('-payment_date')
        
        paginator = Paginator(payments_qs, per_page)
        page_obj = paginator.get_page(page)
        
        payments_data = []
        for payment in page_obj:
            payments_data.append({
                'id': payment.id,
                'amount': float(payment.amount),
                'payment_date': payment.payment_date.isoformat(),
                'payment_method': payment.payment_method,
                'transaction_id': payment.transaction_id,
                'status': payment.status,
                'verification_status': payment.verification_status,
                'tx_ref': payment.tx_ref,
                'loan_id': payment.loan.id,
                'loan_application_id': payment.loan.application_id,
                'notes': payment.notes
            })
        
        # Get pending payment webhooks
        pending_webhooks = PaymentWebhook.objects.filter(
            loan__user=user,
            processed=False
        ).select_related('loan').order_by('-created_at')[:10]
        
        pending_data = []
        for webhook in pending_webhooks:
            pending_data.append({
                'tx_ref': webhook.tx_ref,
                'amount': float(webhook.amount),
                'status': webhook.status,
                'verification_status': webhook.verification_status,
                'verified': webhook.is_verified,
                'verification_attempts': webhook.verification_attempts,
                'created_at': webhook.created_at.isoformat(),
                'loan_id': webhook.loan.id if webhook.loan else None,
                'processing_errors': webhook.processing_errors
            })
        
        return JsonResponse({
            'success': True,
            'data': {
                'payments': payments_data,
                'pending_payments': pending_data,
                'total_payments': paginator.count,
                'total_pending': len(pending_data)
            },
            'pagination': {
                'current_page': page_obj.number,
                'total_pages': paginator.num_pages,
                'has_next': page_obj.has_next(),
                'has_previous': page_obj.has_previous(),
                'total_count': paginator.count,
            }
        })
        
    except Exception as e:
        logger.error(f'Payment history API error: {str(e)}')
        return JsonResponse({
            'success': False,
            'error': f'Failed to retrieve payment history: {str(e)}'
        }, status=500)


@login_required
@require_http_methods(["POST"])
def api_verify_payment(request):
    """API endpoint to manually trigger instant payment verification."""
    try:
        data = json.loads(request.body)
        tx_ref = data.get('tx_ref')
        
        if not tx_ref:
            message = 'Transaction reference is required'
            logger.warning(f'api_verify_payment missing tx_ref from user={getattr(request, "user", None)}')
            return JsonResponse({
                'success': False,
                'message': message,
                'error': message
            }, status=400)
        
        # Check if user owns this payment
        webhook = PaymentWebhook.objects.filter(
            tx_ref=tx_ref,
            loan__user=request.user
        ).first()
        
        if not webhook:
            message = 'Payment not found or access denied'
            logger.info(f'api_verify_payment webhook not found tx_ref={tx_ref} user={getattr(request, "user", None)}')
            return JsonResponse({
                'success': False,
                'message': message,
                'error': message
            }, status=404)
        
        # Trigger INSTANT verification with force reverify
        logger.info(f"Manual instant verification triggered for {tx_ref} by user {request.user.id}")
        success, message = paychangu_service.verify_and_process_payment(
            tx_ref,
            max_retries=5,
            force_reverify=True
        )
        
        # Refresh webhook to get latest status
        webhook.refresh_from_db()
        
        # Get payment status
        payment = Payment.objects.filter(tx_ref=tx_ref).first()
        
        logger.info(f'api_verify_payment result for tx_ref={tx_ref} user={getattr(request, "user", None)} success={success} message={message}')
        return JsonResponse({
            'success': success,
            'message': message,
            'tx_ref': tx_ref,
            'verification_status': webhook.verification_status,
            'processed': webhook.processed,
            'verified': webhook.is_verified,
            'attempts': webhook.verification_attempts,
            'payment_status': payment.status if payment else None
        })
        
    except Exception as e:
        logger.error(f"Error in manual payment verification: {str(e)}")
        import traceback
        logger.error(f"Traceback: {traceback.format_exc()}")
        message = f'Verification error: {str(e)}'
        logger.error(message)
        return JsonResponse({
            'success': False,
            'message': message,
            'error': message
        }, status=500)


@login_required
@require_http_methods(["GET"])
def api_payment_status(request, tx_ref):
    """API endpoint to check payment status."""
    try:
        # Check if user owns this payment
        webhook = PaymentWebhook.objects.filter(
            tx_ref=tx_ref,
            loan__user=request.user
        ).first()
        
        if not webhook:
            return JsonResponse({
                'success': False,
                'error': 'Payment not found or access denied'
            }, status=404)
        
        # Get detailed payment status
        status_data = paychangu_service.get_payment_status(tx_ref)
        
        return JsonResponse({
            'success': True,
            'tx_ref': tx_ref,
            'payment_status': status_data
        })
        
    except Exception as e:
        logger.error(f"Error getting payment status: {str(e)}")
        return JsonResponse({
            'success': False,
            'error': f'Status check error: {str(e)}'
        }, status=500)


@login_required
@require_http_methods(["POST"])
def api_trigger_background_verification(request):
    """API endpoint to trigger background verification for user's payments."""
    try:
        # Run background verification for this user's payments
        user_webhooks = PaymentWebhook.objects.filter(
            loan__user=request.user,
            verification_status__in=['pending', 'verification_failed'],
            verification_attempts__lt=5
        )
        
        results = {
            'total_checked': 0,
            'verified': 0,
            'failed': 0,
            'payments': []
        }
        
        for webhook in user_webhooks:
            results['total_checked'] += 1
            
            success, message = paychangu_service.verify_and_process_payment(webhook.tx_ref)
            
            payment_result = {
                'tx_ref': webhook.tx_ref,
                'success': success,
                'message': message,
                'amount': float(webhook.amount)
            }
            
            if success:
                results['verified'] += 1
            else:
                results['failed'] += 1
            
            results['payments'].append(payment_result)
        
        return JsonResponse({
            'success': True,
            'results': results
        })
        
    except Exception as e:
        logger.error(f"Error in background verification: {str(e)}")
        return JsonResponse({
            'success': False,
            'error': f'Background verification error: {str(e)}'
        }, status=500)


@login_required
def api_admin_payments(request):
    """API endpoint for admin to get all payments with loan details"""
    if not request.user.is_staff:
        return JsonResponse({
            'success': False,
            'error': 'Permission denied'
        }, status=403)
    
    try:
        page = int(request.GET.get('page', 1))
        per_page = int(request.GET.get('per_page', 10))
        search = request.GET.get('search', '')
        status_filter = request.GET.get('status', 'all')
        verification_filter = request.GET.get('verification', 'all')
        method_filter = request.GET.get('method', 'all')
        payment_id = request.GET.get('payment_id')

        # If a single payment id is requested, return detailed payment JSON
        if payment_id:
            try:
                payment = Payment.objects.select_related('loan', 'loan__user', 'loan__branch').get(id=int(payment_id))
            except (Payment.DoesNotExist, ValueError):
                return JsonResponse({'success': False, 'error': 'Payment not found'}, status=404)

            user = payment.loan.user if payment.loan else None
            payment_data = {
                'id': payment.id,  # type: ignore[attr-defined]
                'amount': float(payment.amount) if payment.amount is not None else 0,
                'payment_date': payment.payment_date.isoformat() if payment.payment_date else None,
                'payment_method': payment.payment_method or 'N/A',
                'transaction_id': payment.transaction_id or 'N/A',
                'status': payment.status,
                'verification_status': payment.verification_status,
                'tx_ref': payment.tx_ref or 'N/A',
                'verification_attempts': payment.verification_attempts,
                'last_verification_attempt': payment.last_verification_attempt.isoformat() if payment.last_verification_attempt else None,
                'notes': payment.notes or '',
                'created_at': payment.created_at.isoformat() if payment.created_at else None,
                'metadata': getattr(payment, 'metadata', None),
                'loan_id': payment.loan.id if payment.loan else None,
                'borrower_name': f"{user.first_name} {user.last_name}".strip() if user else getattr(payment, 'borrower_name', None),
            }

            return JsonResponse({'success': True, 'payment': payment_data})
        
        # Base queryset with related data
        payments = Payment.objects.select_related(
            'loan', 
            'loan__user', 
            'loan__branch'
        ).all()
        
        # Apply filters
        if search:
            from django.db.models import Q
            payments = payments.filter(
                Q(transaction_id__icontains=search) |
                Q(tx_ref__icontains=search) |
                Q(loan__application_id__icontains=search) |
                Q(loan__user__first_name__icontains=search) |
                Q(loan__user__last_name__icontains=search) |
                Q(loan__user__email__icontains=search) |
                Q(notes__icontains=search)
            )
        
        if status_filter != 'all':
            payments = payments.filter(status=status_filter)
            
        if verification_filter != 'all':
            payments = payments.filter(verification_status=verification_filter)
            
        if method_filter != 'all':
            payments = payments.filter(payment_method=method_filter)
        
        # Order by latest first
        payments = payments.order_by('-payment_date')
        
        # Pagination
        from django.core.paginator import Paginator
        paginator = Paginator(payments, per_page)
        payments_page = paginator.get_page(page)
        
        # Serialize payments data
        payments_data = []
        for payment in payments_page:
            user = payment.loan.user
            # Only label as 'successful' if verification_status == 'verified'
            status_label = 'successful' if payment.verification_status == 'verified' else payment.status
            payments_data.append({
                'id': payment.id,
                'amount': float(payment.amount),
                'payment_date': payment.payment_date.isoformat(),
                'payment_method': payment.payment_method or 'N/A',
                'transaction_id': payment.transaction_id or 'N/A',
                'status': status_label,
                'verification_status': payment.verification_status,
                'tx_ref': payment.tx_ref or 'N/A',
                'verification_attempts': payment.verification_attempts,
                'last_verification_attempt': payment.last_verification_attempt.isoformat() if payment.last_verification_attempt else None,
                'notes': payment.notes or '',
                'created_at': payment.created_at.isoformat(),
                'loan': {
                    'id': payment.loan.id,
                    'application_id': payment.loan.application_id or f'LOAN-{payment.loan.id}',
                    'amount': float(payment.loan.amount),
                    'remaining_balance': float(payment.loan.remaining_balance),
                    'status': payment.loan.status,
                    'branch_name': payment.loan.branch.branch_name if payment.loan.branch else 'Not Assigned',
                    'loan_purpose': payment.loan.loan_purpose or 'General',
                },
                'user': {
                    'id': user.id,
                    'name': f"{user.first_name} {user.last_name}".strip() or user.email,
                    'email': user.email,
                    'phone': getattr(user, 'phone', 'N/A')
                },
                'time_ago': get_time_ago(payment.payment_date)
            })
        
        # Get summary statistics
        from django.db.models import Sum, Count, Q
        stats = Payment.objects.aggregate(
            total_payments=Count('id'),
            total_amount=Sum('amount'),
            completed_payments=Count('id', filter=Q(status='completed')),
            pending_payments=Count('id', filter=Q(status='pending')),
            failed_payments=Count('id', filter=Q(status='failed')),
            verified_payments=Count('id', filter=Q(verification_status='verified'))
        )
        
        # Convert Decimal to float for JSON serialization
        stats['total_amount'] = float(stats['total_amount'] or 0)
        
        return JsonResponse({
            'success': True,
            'payments': payments_data,
            'pagination': {
                'current_page': payments_page.number,
                'total_pages': paginator.num_pages,
                'total': paginator.count,
                'has_next': payments_page.has_next(),
                'has_previous': payments_page.has_previous()
            },
            'stats': stats
        })
    
    except Exception as e:
        import traceback
        logger.error(f'Admin payments API error: {str(e)}')
        logger.error(f'Traceback: {traceback.format_exc()}')
        return JsonResponse({
            'success': False,
            'error': f'Failed to retrieve payments: {str(e)}'
        }, status=500)


@login_required
def admin_payment_detail(request, payment_id):
    """Render a full admin payment detail page using the payments_history template."""
    if not request.user.is_staff:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("You don't have permission to access this page.")

    payment = get_object_or_404(Payment.objects.select_related('loan', 'loan__user'), id=payment_id)

    # Get webhook metadata if available
    webhook = PaymentWebhook.objects.filter(tx_ref=payment.tx_ref).first() if payment.tx_ref else None
    metadata = webhook.metadata if webhook else getattr(payment, 'metadata', None)

    # Format verification status for display
    verification_status_display = payment.verification_status.replace('_', ' ').title() if payment.verification_status else '-'

    # Provide the payment object to the template
    return render(request, 'systems_admins/history/payments_history.html', {
        'payment': payment,
        'metadata': metadata,
        'verification_status_display': verification_status_display,
        'page_title': f'Payment #{payment.id} Details',  # type: ignore[attr-defined]
    })


@login_required
def download_payment_receipt(request, payment_id):
    """Render the payment receipt page for download."""
    if not request.user.is_staff:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("You don't have permission to access this page.")

    payment = get_object_or_404(Payment.objects.select_related('loan', 'loan__user'), id=payment_id)

    # Get webhook metadata if available
    webhook = PaymentWebhook.objects.filter(tx_ref=payment.tx_ref).first() if payment.tx_ref else None
    metadata = webhook.metadata if webhook else getattr(payment, 'metadata', None)

    # Format verification status for display
    verification_status_display = payment.verification_status.replace('_', ' ').title() if payment.verification_status else '-'

    # Provide the payment object to the template
    return render(request, 'systems_admins/history/payment_receipt.html', {
        'payment': payment,
        'metadata': metadata,
        'verification_status_display': verification_status_display,
        'page_title': f'Payment #{payment.id} Receipt',  # type: ignore[attr-defined]
    })


@login_required
@require_http_methods(["POST"])
def api_mark_payment_verified(request):
    """API endpoint for admin to manually mark a payment as verified using the same flow as automatic verification."""
    if not request.user.is_staff:
        return JsonResponse({
            'success': False,
            'error': 'Permission denied. Admin access required.'
        }, status=403)
    
    try:
        data = json.loads(request.body)
        tx_ref = data.get('tx_ref')
        
        if not tx_ref:
            message = 'Transaction reference is required'
            logger.warning(f'api_mark_payment_verified missing tx_ref from user={getattr(request, "user", None)}')
            return JsonResponse({
                'success': False,
                'message': message,
                'error': message
            }, status=400)
        
        # Find the payment webhook to ensure it exists
        webhook = PaymentWebhook.objects.filter(tx_ref=tx_ref).first()
        if not webhook:
            message = f'Payment webhook not found for tx_ref: {tx_ref}'
            logger.info(f'api_mark_payment_verified webhook not found tx_ref={tx_ref} user={getattr(request, "user", None)}')
            return JsonResponse({
                'success': False,
                'message': message,
                'error': message
            }, status=404)
        
        # Use the EXACT SAME flow as automatic verification
        # This ensures identical processing logic, balance updates, and error handling
        logger.info(f"Manual verification triggered by admin {request.user.email} for {tx_ref}")
        logger.info("Using same verification flow as automatic verification...")
        
        # Call the same service method used by automatic verification
        # force_reverify=True ensures it processes even if already verified
        # force_complete=True allows manual override of failed states
        success, message = paychangu_service.verify_and_process_payment(
            tx_ref=tx_ref,
            max_retries=1,  # Single attempt for manual verification
            force_reverify=True,  # Force re-verification even if already verified
            force_complete=True   # Allow manual completion even if API fails
        )
        
        # Refresh webhook to get latest status after processing
        webhook.refresh_from_db()
        
        # Get payment record after processing
        payment = Payment.objects.filter(tx_ref=tx_ref).first()
        
        if success:
            # Add manual verification note to the payment
            if payment and payment.notes:
                if f'Manually verified by admin {request.user.email}' not in payment.notes:
                    payment.notes += f' | Manually verified by admin {request.user.email} on {timezone.now()}'
                    payment.save(update_fields=['notes'])
            elif payment:
                payment.notes = f'Manually verified by admin {request.user.email} on {timezone.now()}'
                payment.save(update_fields=['notes'])
            
            # Log the manual verification activity
            if payment and payment.loan:
                log_payment_activity(
                    user=request.user,
                    action='MANUAL_PAYMENT_VERIFICATION',
                    payment=payment,
                    loan=payment.loan,
                    details={
                        'tx_ref': tx_ref,
                        'amount': float(payment.amount) if payment.amount else 0,
                        'admin_user': request.user.email,
                        'manual_verification': True,
                        'verification_message': message,
                        'verification_status': payment.verification_status,
                        'loan_status': payment.loan.status,
                        'remaining_balance': float(payment.loan.remaining_balance)
                    }
                )
            
            logger.info(f"Manual verification successful for {tx_ref} by admin {request.user.email}")
            
            # Return detailed response
            response_data = {
                'success': True,
                'message': f'Payment successfully verified using automatic verification flow. {message}',
                'tx_ref': tx_ref,
                'verification_status': webhook.verification_status,
                'processed': webhook.processed,
                'verified': webhook.is_verified,
                'attempts': webhook.verification_attempts
            }
            
            if payment:
                response_data['payment'] = {
                    'id': payment.id,  # type: ignore[attr-defined]
                    'amount': float(payment.amount),
                    'status': payment.status,
                    'verification_status': payment.verification_status,
                    'payment_date': payment.payment_date.isoformat()
                }
                
                if payment.loan:
                    response_data['loan'] = {
                        'id': payment.loan.id,
                        'application_id': payment.loan.application_id,
                        'remaining_balance': float(payment.loan.remaining_balance),
                        'amount_paid': float(payment.loan.amount_paid),
                        'status': payment.loan.status
                    }
            
            logger.info(f'api_mark_payment_verified success tx_ref={tx_ref} admin={getattr(request.user, "email", None)} message={message}')
            return JsonResponse(response_data)
            
        else:
            # Verification failed - provide detailed error information
            logger.error(f"Manual verification failed for {tx_ref}: {message}")
            
            logger.error(f'api_mark_payment_verified failed tx_ref={tx_ref} admin={getattr(request.user, "email", None)} message={message}')
            return JsonResponse({
                'success': False,
                'message': f'Manual verification failed using automatic verification flow: {message}',
                'tx_ref': tx_ref,
                'verification_status': webhook.verification_status,
                'processed': webhook.processed,
                'verified': webhook.is_verified,
                'attempts': webhook.verification_attempts,
                'error_details': {
                    'processing_errors': webhook.processing_errors,
                    'verification_data': webhook.verification_data
                }
            }, status=400)
        
    except Exception as e:
        tx_ref_value = locals().get('tx_ref', 'unknown')
        logger.error(f"Error in manual payment verification for {tx_ref_value}: {str(e)}")
        import traceback
        logger.error(f"Traceback: {traceback.format_exc()}")
        message = f'Manual verification system error: {str(e)}'
        logger.error(message)
        return JsonResponse({
            'success': False,
            'message': message,
            'error': message
        }, status=500)


def get_time_ago(datetime_obj):
    """Helper function to get human readable time ago"""
    now = timezone.now()
    diff = now - datetime_obj
    
    if diff.days > 0:
        return f"{diff.days} day{'s' if diff.days > 1 else ''} ago"
    elif diff.seconds > 3600:
        hours = diff.seconds // 3600
        return f"{hours} hour{'s' if hours > 1 else ''} ago"
    elif diff.seconds > 60:
        minutes = diff.seconds // 60
        return f"{minutes} minute{'s' if minutes > 1 else ''} ago"
    else:
        return "Just now"
