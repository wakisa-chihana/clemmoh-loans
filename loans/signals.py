from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone
from .models import Loan, LoanCommission
from django.conf import settings
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.utils.html import strip_tags
@receiver(post_save, sender=LoanCommission)
def send_commission_awarded_email(sender, instance, created, **kwargs):
    """
    Send an email to the admin when a commission is awarded.
    Only send when awarded is set to True and was previously False.
    """
    if not instance.awarded:
        return
    # Only send if just awarded (not on every save)
    if not created:
        try:
            old = LoanCommission.objects.get(pk=instance.pk)
            if old.awarded:
                return  # Already awarded before
        except LoanCommission.DoesNotExist:
            pass
    subject = "Commission Awarded"
    context = {
        'loan_id': instance.loan_id,
        'commission_amount': instance.amount,
        'commission_percentage': instance.percentage_used,
        'awarded_at': instance.awarded_at or instance.calculated_at,
    }
    html_message = render_to_string('emails/commission_awarded_notification.html', context)
    plain_message = strip_tags(html_message)
    recipient = [instance.admin.email]
    send_mail(subject, plain_message, settings.DEFAULT_FROM_EMAIL, recipient, html_message=html_message, fail_silently=True)
from messaging.services.messaging_service import MessagingService
from messaging.models import LoanRejectionReason
from loans.services.penalty_rescheduling_service import PenaltyReschedulingService


@receiver(post_save, sender=Loan)
def handle_loan_status_change(sender, instance, created, **kwargs):
    """
    Handle loan status changes, particularly rejections and schedule generation.
    """
    if created:
        return  # Don't process on creation
    
    # Check if status changed to 'rejected'
    if instance.status == 'rejected' and instance.rejection_reason:
        # Only send message if rejected_at is set (to avoid duplicate messages)
        if instance.rejected_at:
            # Find the rejection reason that matches the template
            try:
                rejection_reason = LoanRejectionReason.objects.filter(
                    message_template=instance.rejection_reason,
                    is_active=True
                ).first()
                
                if rejection_reason:
                    # Send rejection message
                    MessagingService.send_loan_rejection_message(instance, rejection_reason)
            except Exception as e:
                # Log error but don't break the save
                print(f"Failed to send rejection message for loan {instance.id}: {e}")
    
    # Check if status changed to 'approved' and no schedules exist yet
    if instance.status == 'approved' and not instance.schedules.exists():
        try:
            # Generate loan repayment schedule if not already generated
            schedule_generated = PenaltyReschedulingService.generate_loan_schedule(instance)
            if not schedule_generated:
                print(f"Warning: Failed to generate schedule for loan {instance.id} when it was approved")
        except Exception as e:
            print(f"Error generating schedule for loan {instance.id}: {e}")
    
    # Check if status changed to 'active' and no schedules exist yet
    if instance.status == 'active' and not instance.schedules.exists():
        try:
            # Generate loan repayment schedule if not already generated
            schedule_generated = PenaltyReschedulingService.generate_loan_schedule(instance)
            if not schedule_generated:
                print(f"Warning: Failed to generate schedule for loan {instance.id} when it became active")
        except Exception as e:
            print(f"Error generating schedule for loan {instance.id}: {e}")