from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone
from .models import Loan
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