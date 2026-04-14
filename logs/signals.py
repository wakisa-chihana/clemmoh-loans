from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone
from datetime import timedelta
from .models import (
    UserAudit, LoanAudit, AdminAudit, 
    PaymentAudit, DocumentAudit, BackgroundTasksAudit
)


def cleanup_old_audits(sender):
    """Delete audit records older than 5 days"""
    cutoff_date = timezone.now() - timedelta(days=5)
    sender.objects.filter(created_at__lt=cutoff_date).delete()


# Auto-cleanup when new records are created
@receiver(post_save, sender=UserAudit)
def cleanup_old_user_audits(sender, created, **kwargs):
    if created:
        cleanup_old_audits(sender)


@receiver(post_save, sender=LoanAudit)
def cleanup_old_loan_audits(sender, created, **kwargs):
    if created:
        cleanup_old_audits(sender)


@receiver(post_save, sender=AdminAudit)
def cleanup_old_admin_audits(sender, created, **kwargs):
    if created:
        cleanup_old_audits(sender)


@receiver(post_save, sender=PaymentAudit)
def cleanup_old_payment_audits(sender, created, **kwargs):
    if created:
        cleanup_old_audits(sender)


@receiver(post_save, sender=DocumentAudit)
def cleanup_old_document_audits(sender, created, **kwargs):
    if created:
        cleanup_old_audits(sender)


@receiver(post_save, sender=BackgroundTasksAudit)
def cleanup_old_background_audits(sender, created, **kwargs):
    if created:
        cleanup_old_audits(sender)
