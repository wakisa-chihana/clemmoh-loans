from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone
from .models import Loan
from messaging.services.messaging_service import MessagingService
from messaging.models import LoanRejectionReason


@receiver(post_save, sender=Loan)
def handle_loan_status_change(sender, instance, created, **kwargs):
    """
    Handle loan status changes, particularly rejections.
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