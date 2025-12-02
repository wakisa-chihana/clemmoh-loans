from django.shortcuts import render, get_object_or_404
from django.http import JsonResponse, HttpResponse
from django.contrib.auth.decorators import login_required
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django.conf import settings
from django.utils import timezone
from loans.models import Loan
from .models import Payment, PaymentWebhook
from decimal import Decimal
import json
import hashlib
import hmac
import uuid


@login_required
def payments_page(request):
    """Render the payments page where users can select loans to pay."""
    return render(request, 'systems_users/payments.html')


@login_required
def api_user_loans(request):
    """API endpoint to get user's loans that can be paid."""
    user = request.user
    
    # Get loans that are approved or active and have remaining balance
    loans = Loan.objects.filter(
        user=user,
        status__in=['approved', 'active'],
        remaining_balance__gt=0
    ).select_related('branch').order_by('-applied_at')
    
    loans_data = []
    for loan in loans:
        loans_data.append({
            'id': loan.id,
            'application_id': loan.application_id or f'LOAN-{loan.id}',
            'amount': float(loan.amount),
            'remaining_balance': float(loan.remaining_balance),
            'weekly_payment': float(loan.weekly_payment) if loan.weekly_payment else 0,
            'status': loan.status,
            'due_date': loan.due_date.isoformat() if loan.due_date else None,
            'branch_name': loan.branch.branch_name if loan.branch else 'Not Assigned',
            'loan_purpose': loan.loan_purpose or 'General',
        })
    
    return JsonResponse({
        'success': True,
        'loans': loans_data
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
        
        if loan.status not in ['approved', 'active']:
            return JsonResponse({
                'success': False,
                'error': 'Loan is not in a payable state'
            }, status=400)
        
        if amount <= 0:
            return JsonResponse({
                'success': False,
                'error': 'Invalid payment amount'
            }, status=400)
        
        if amount > loan.remaining_balance:
            return JsonResponse({
                'success': False,
                'error': f'Payment amount cannot exceed remaining balance of MWK {loan.remaining_balance}'
            }, status=400)
        
        # Generate transaction reference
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
            processed=False
        )
        
        # Return PayChangu configuration
        return JsonResponse({
            'success': True,
            'payment_config': {
                'public_key': getattr(settings, 'PAYCHANGU_PUBLIC_KEY', 'pub-test-Z2fK1oH31qEvBjtf7FnBhp6CtMZ0vpMW'),
                'tx_ref': tx_ref,
                'amount': float(amount),
                'currency': 'MWK',
                'callback_url': request.build_absolute_uri('/payments/webhook/'),
                'return_url': request.build_absolute_uri('/payments/success/'),
                'customer': {
                    'email': request.user.email or 'user@example.com',
                    'first_name': request.user.first_name or 'Customer',
                    'last_name': request.user.last_name or 'User',
                },
                'customization': {
                    'title': f'Loan Payment - {loan.application_id or loan.id}',
                    'description': f'Payment for loan {loan.application_id or loan.id}',
                },
                'meta': {
                    'loan_id': loan_id,
                    'user_id': request.user.id,
                    'webhook_id': webhook.id
                }
            }
        })
        
    except Exception as e:
        import traceback
        print(f"Payment initiation error: {str(e)}")
        print(traceback.format_exc())
        return JsonResponse({
            'success': False,
            'error': f'Technical error: {str(e)}'
        }, status=500)


@csrf_exempt
@require_http_methods(["POST"])
def paychangu_webhook(request):
    """Handle PayChangu webhook notifications."""
    try:
        # Parse webhook data
        webhook_data = json.loads(request.body)
        event_type = webhook_data.get('event', 'payment.completed')
        tx_ref = webhook_data.get('tx_ref')
        status = webhook_data.get('status')
        amount = Decimal(str(webhook_data.get('amount', 0)))
        
        # Find webhook record
        webhook = PaymentWebhook.objects.filter(tx_ref=tx_ref).first()
        if not webhook:
            return HttpResponse('Webhook record not found', status=404)
        
        # Update webhook record
        webhook.event_type = event_type
        webhook.status = status
        webhook.amount = amount
        webhook.payload = webhook_data
        webhook.completed_at = timezone.now()
        webhook.save()
        
        # Process successful payment
        if status in ['successful', 'completed'] and not webhook.processed:
            try:
                # Create payment record
                payment = Payment.objects.create(
                    loan=webhook.loan,
                    amount=amount,
                    payment_method='paychangu',
                    transaction_id=webhook_data.get('transaction_id', tx_ref),
                    status='completed',
                    notes=f'PayChangu payment - {tx_ref}'
                )
                
                # Update loan balance
                loan = webhook.loan
                loan.amount_paid += amount
                loan.remaining_balance -= amount
                
                # Update loan status based on remaining balance
                if loan.remaining_balance <= 0:
                    loan.status = 'paid'
                    loan.closed_at = timezone.now()
                elif loan.status == 'approved':
                    loan.status = 'active'
                
                loan.save()
                
                # Mark webhook as processed
                webhook.processed = True
                webhook.processing_errors = None
                webhook.save()
                
            except Exception as e:
                webhook.processing_errors = str(e)
                webhook.save()
                return HttpResponse(f'Processing error: {str(e)}', status=500)
        
        return HttpResponse('OK', status=200)
        
    except Exception as e:
        return HttpResponse(f'Webhook error: {str(e)}', status=500)


@login_required
def payment_success(request):
    """Payment success page."""
    tx_ref = request.GET.get('tx_ref')
    return render(request, 'systems_users/payments/payment_success.html', {
        'tx_ref': tx_ref
    })


@login_required
def payment_cancel(request):
    """Payment cancelled page."""
    tx_ref = request.GET.get('tx_ref')
    return render(request, 'systems_users/payments/payment_cancel.html', {
        'tx_ref': tx_ref
    })
