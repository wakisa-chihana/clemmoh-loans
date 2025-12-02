"""
Payment System Diagnostic Script
Run: python manage.py shell < payments/diagnostics.py
"""

from payments.models import PaymentWebhook, Payment
from loans.models import Loan
from django.utils import timezone
from django.db import models
from datetime import timedelta

print("\n" + "="*70)
print("PAYMENT SYSTEM DIAGNOSTICS")
print("="*70 + "\n")

# Check recent payments
recent_payments = Payment.objects.all().order_by('-created_at')[:10]
print(f"📊 Recent Payments (Last 10):")
print("-" * 70)
for p in recent_payments:
    print(f"  {p.tx_ref or 'N/A':<30} | MWK {p.amount:>10,.2f} | {p.status:<12} | {p.verification_status}")
print()

# Check pending webhooks
pending_webhooks = PaymentWebhook.objects.filter(processed=False).order_by('-created_at')[:10]
print(f"⏳ Pending Webhooks (Last 10):")
print("-" * 70)
if pending_webhooks.exists():
    for w in pending_webhooks:
        print(f"  {w.tx_ref:<30} | MWK {w.amount:>10,.2f} | {w.verification_status:<15} | Attempts: {w.verification_attempts}/5")
else:
    print("  ✓ No pending webhooks")
print()

# Check failed verifications
failed_webhooks = PaymentWebhook.objects.filter(
    verification_status__in=['verification_failed', 'max_attempts_reached']
).order_by('-created_at')[:5]
print(f"❌ Failed Verifications (Last 5):")
print("-" * 70)
if failed_webhooks.exists():
    for w in failed_webhooks:
        print(f"  {w.tx_ref:<30} | {w.verification_status:<20} | Error: {w.processing_errors or 'N/A'}")
else:
    print("  ✓ No failed verifications")
print()

# Check loans with payments
loans_with_payments = Loan.objects.filter(
    amount_paid__gt=0
).order_by('-applied_at')[:5]
print(f"💰 Loans with Payments (Last 5):")
print("-" * 70)
if loans_with_payments.exists():
    for loan in loans_with_payments:
        paid_pct = (loan.amount_paid / loan.total_amount_to_repay * 100) if loan.total_amount_to_repay else 0
        print(f"  Loan #{loan.id:<5} | Paid: MWK {loan.amount_paid:>10,.2f} | Balance: MWK {loan.remaining_balance:>10,.2f} | {loan.status:<10} | {paid_pct:.1f}%")
else:
    print("  ℹ️  No loans with payments yet")
print()

# Statistics
total_payments = Payment.objects.filter(status='completed').count()
total_amount_paid = Payment.objects.filter(status='completed').aggregate(
    total=models.Sum('amount')
)['total'] or 0

print(f"📈 System Statistics:")
print("-" * 70)
print(f"  Total Completed Payments: {total_payments}")
print(f"  Total Amount Processed: MWK {total_amount_paid:,.2f}")
print(f"  Pending Verifications: {PaymentWebhook.objects.filter(processed=False).count()}")
print(f"  Failed Verifications: {PaymentWebhook.objects.filter(verification_status__in=['verification_failed', 'max_attempts_reached']).count()}")
print()

# Recent activity (last 24 hours)
last_24h = timezone.now() - timedelta(hours=24)
recent_activity = PaymentWebhook.objects.filter(created_at__gte=last_24h)
print(f"🕐 Last 24 Hours Activity:")
print("-" * 70)
print(f"  Total Webhooks: {recent_activity.count()}")
print(f"  Verified: {recent_activity.filter(is_verified=True).count()}")
print(f"  Pending: {recent_activity.filter(processed=False).count()}")
print(f"  Failed: {recent_activity.filter(verification_status='verification_failed').count()}")
print()

print("="*70)
print("To verify pending payments, run:")
print("  python manage.py verify_payments --all")
print("="*70 + "\n")
