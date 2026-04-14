from django.db import models
from django.conf import settings
from django.utils import timezone


class UserAudit(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='audits')
    action = models.CharField(max_length=100)
    performed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='performed_user_audits')
    details = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ('-created_at',)

    def __str__(self):
        return f"UserAudit {self.action} on {self.user_id} by {self.performed_by_id}"


class AdminAudit(models.Model):
    admin = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='admin_audits')
    action = models.CharField(max_length=100)
    performed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='performed_admin_audits')
    details = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ('-created_at',)

    def __str__(self):
        return f"AdminAudit {self.action} on {self.admin_id} by {self.performed_by_id}"


class LoanAudit(models.Model):
    loan = models.ForeignKey('loans.Loan', on_delete=models.CASCADE, related_name='audits')
    action = models.CharField(max_length=100)
    performed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='performed_loan_audits')
    details = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ('-created_at',)

    def __str__(self):
        return f"LoanAudit {self.action} on {self.loan_id} by {self.performed_by_id}"


class PaymentAudit(models.Model):
    payment = models.ForeignKey('payments.Payment', on_delete=models.CASCADE, related_name='audits', null=True, blank=True)
    webhook = models.ForeignKey('payments.PaymentWebhook', on_delete=models.CASCADE, related_name='audits', null=True, blank=True)
    action = models.CharField(max_length=100)
    amount = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    previous_status = models.CharField(max_length=50, null=True, blank=True)
    new_status = models.CharField(max_length=50, null=True, blank=True)
    previous_balance = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    new_balance = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    performed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='performed_payment_audits')
    transaction_reference = models.CharField(max_length=200, null=True, blank=True)
    details = models.TextField(null=True, blank=True)
    metadata = models.JSONField(null=True, blank=True, default=dict)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ('-created_at',)
        indexes = [
            models.Index(fields=['action']),
            models.Index(fields=['created_at']),
            models.Index(fields=['transaction_reference']),
        ]

    def __str__(self):
        return f"PaymentAudit {self.action} - {self.amount or 'N/A'} ({self.transaction_reference or 'no ref'})"


class DocumentAudit(models.Model):
    document = models.ForeignKey('users.UserDocument', on_delete=models.CASCADE, related_name='audits')
    action = models.CharField(max_length=100)
    previous_status = models.CharField(max_length=50, null=True, blank=True)
    new_status = models.CharField(max_length=50, null=True, blank=True)
    performed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='performed_document_audits')
    rejection_reason = models.TextField(null=True, blank=True)
    details = models.TextField(null=True, blank=True)
    metadata = models.JSONField(null=True, blank=True, default=dict)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ('-created_at',)
        indexes = [
            models.Index(fields=['action']),
            models.Index(fields=['created_at']),
            models.Index(fields=['document']),
        ]

    def __str__(self):
        return f"DocumentAudit {self.action} on {self.document.document_type} by {self.performed_by or 'system'}"


class BackgroundTasksAudit(models.Model):
    task_name = models.CharField(max_length=200, help_text="Name of the background task function")
    task_id = models.CharField(max_length=100, null=True, blank=True, help_text="Unique task identifier")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='background_task_audits')
    status = models.CharField(max_length=20, choices=[
        ('pending', 'Pending'),
        ('running', 'Running'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
        ('cancelled', 'Cancelled'),
    ], default='pending')
    parameters = models.JSONField(null=True, blank=True, default=dict, help_text="Parameters passed to the task")
    result_summary = models.JSONField(null=True, blank=True, default=dict, help_text="Summary of task results")
    error_details = models.TextField(null=True, blank=True, help_text="Error message if task failed")
    execution_time_ms = models.IntegerField(null=True, blank=True, help_text="Total execution time in milliseconds")
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ('-created_at',)
        indexes = [
            models.Index(fields=['task_name']),
            models.Index(fields=['status']),
            models.Index(fields=['created_at']),
        ]

    def __str__(self):
        return f"BackgroundTask {self.task_name} ({self.status}) - {self.task_id or 'N/A'}"

    def mark_completed(self, result_summary=None, execution_time_ms=None):
        """Mark the task as completed"""
        self.status = 'completed'
        self.completed_at = timezone.now()
        
        update_fields = ['status', 'completed_at']
        
        if result_summary:
            self.result_summary = result_summary
            update_fields.append('result_summary')
        
        if execution_time_ms:
            self.execution_time_ms = execution_time_ms
            update_fields.append('execution_time_ms')
        
        self.save(update_fields=update_fields)

    def mark_failed(self, error_details=None, execution_time_ms=None):
        """Mark the task as failed"""
        self.status = 'failed'
        self.completed_at = timezone.now()
        
        update_fields = ['status', 'completed_at']
        
        if error_details:
            self.error_details = error_details
            update_fields.append('error_details')
        
        if execution_time_ms:
            self.execution_time_ms = execution_time_ms
            update_fields.append('execution_time_ms')
        
        self.save(update_fields=update_fields)
