from django.db import models
from django.conf import settings
from django.utils import timezone
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericForeignKey


class ActivityLog(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='activity_logs')
    action = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    content_type = models.ForeignKey(ContentType, null=True, blank=True, on_delete=models.SET_NULL)
    object_id = models.CharField(max_length=255, null=True, blank=True)
    content_object = GenericForeignKey('content_type', 'object_id')
    metadata = models.JSONField(null=True, blank=True, default=dict)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ('-created_at',)

    def __str__(self):
        return f"{self.action} by {self.user or 'system'} at {self.created_at.isoformat()}"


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


class SecurityAudit(models.Model):
    SEVERITY_CHOICES = [
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('high', 'High'),
        ('critical', 'Critical'),
    ]
    
    EVENT_TYPES = [
        ('login_failed', 'Failed Login'),
        ('account_locked', 'Account Locked'),
        ('suspicious_activity', 'Suspicious Activity'),
        ('unauthorized_access', 'Unauthorized Access'),
        ('password_change', 'Password Change'),
        ('email_change', 'Email Change'),
        ('permission_denied', 'Permission Denied'),
        ('data_export', 'Data Export'),
        ('bulk_operation', 'Bulk Operation'),
        ('admin_override', 'Admin Override'),
    ]
    
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='security_audits')
    event_type = models.CharField(max_length=50, choices=EVENT_TYPES)
    severity = models.CharField(max_length=20, choices=SEVERITY_CHOICES, default='medium')
    description = models.TextField()
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(null=True, blank=True)
    metadata = models.JSONField(null=True, blank=True, default=dict)
    resolved = models.BooleanField(default=False)
    resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='resolved_security_audits')
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ('-created_at',)
        indexes = [
            models.Index(fields=['event_type', 'severity']),
            models.Index(fields=['created_at']),
            models.Index(fields=['user']),
            models.Index(fields=['resolved']),
        ]

    def __str__(self):
        return f"SecurityAudit {self.event_type} ({self.severity}) - {self.user or 'unknown'}"

    def mark_resolved(self, resolved_by=None):
        self.resolved = True
        self.resolved_by = resolved_by
        self.resolved_at = timezone.now()
        self.save()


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


class SystemAudit(models.Model):
    SYSTEM_ACTIONS = [
        ('maintenance_start', 'Maintenance Started'),
        ('maintenance_end', 'Maintenance Ended'),
        ('backup_created', 'Backup Created'),
        ('backup_restored', 'Backup Restored'),
        ('data_migration', 'Data Migration'),
        ('config_change', 'Configuration Change'),
        ('bulk_update', 'Bulk Update'),
        ('system_error', 'System Error'),
        ('performance_alert', 'Performance Alert'),
        ('security_scan', 'Security Scan'),
    ]
    
    action = models.CharField(max_length=50, choices=SYSTEM_ACTIONS)
    component = models.CharField(max_length=100, null=True, blank=True)
    description = models.TextField()
    performed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='performed_system_audits')
    success = models.BooleanField(default=True)
    error_message = models.TextField(null=True, blank=True)
    metadata = models.JSONField(null=True, blank=True, default=dict)
    duration_seconds = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ('-created_at',)
        indexes = [
            models.Index(fields=['action']),
            models.Index(fields=['created_at']),
            models.Index(fields=['success']),
        ]

    def __str__(self):
        status = "SUCCESS" if self.success else "FAILED"
        return f"SystemAudit {self.action} ({status}) - {self.component or 'system'}"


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
    started_at = models.DateTimeField(null=True, blank=True, help_text="When the task started")
    completed_at = models.DateTimeField(null=True, blank=True, help_text="When the task completed")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ('-created_at',)
        indexes = [
            models.Index(fields=['task_name', 'status']),
            models.Index(fields=['created_at']),
            models.Index(fields=['user']),
            models.Index(fields=['status']),
            models.Index(fields=['task_id']),
        ]

    def __str__(self):
        return f"BackgroundTasksAudit {self.task_name} ({self.status}) - {self.user or 'system'}"

    def mark_started(self):
        """Mark the task as started"""
        self.status = 'running'
        self.started_at = timezone.now()
        self.save(update_fields=['status', 'started_at'])

    def mark_completed(self, result_summary=None, execution_time_ms=None):
        """Mark the task as completed"""
        self.status = 'completed'
        self.completed_at = timezone.now()
        
        # Build update_fields dynamically to only include changed fields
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
        
        # Build update_fields dynamically to only include changed fields
        update_fields = ['status', 'completed_at']
        
        if error_details:
            self.error_details = error_details
            update_fields.append('error_details')
        
        if execution_time_ms:
            self.execution_time_ms = execution_time_ms
            update_fields.append('execution_time_ms')
        
        self.save(update_fields=update_fields)
