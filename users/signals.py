from django.db.models.signals import post_save
from django.dispatch import receiver
from .models import AdminProfile
from .email_utils import send_admin_assignment_email

@receiver(post_save, sender=AdminProfile)
def notify_admin_assignment(sender, instance, created, **kwargs):
    if created:
        send_admin_assignment_email(instance)
