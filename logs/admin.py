from django.contrib import admin
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from .models import (
    ActivityLog, UserAudit, LoanAudit, AdminAudit, 
    SecurityAudit, PaymentAudit, DocumentAudit, 
    SystemAudit, BackgroundTasksAudit
)


@admin.register(ActivityLog)
class ActivityLogAdmin(admin.ModelAdmin):
    list_display = (
        'action', 'get_user_display', 'content_type',
        'ip_address', 'severity_display', 'created_at'
    )
    list_filter = ('content_type', 'created_at')
    search_fields = ('action', 'description', 'user__email', 'ip_address')
    raw_id_fields = ('user', 'content_type')
    ordering = ('-created_at',)
    date_hierarchy = 'created_at'
    readonly_fields = ('created_at', 'content_object')
    
    fieldsets = (
        ('Activity Information', {
            'fields': ('user', 'action', 'description')
        }),
        ('Target Object', {
            'fields': ('content_type', 'object_id', 'content_object'),
            'classes': ('collapse',)
        }),
        ('Context', {
            'fields': ('ip_address', 'metadata'),
            'classes': ('collapse',)
        }),
        ('Timestamp', {
            'fields': ('created_at',)
        }),
    )
    
    @admin.display(description='User', ordering='user__email')
    def get_user_display(self, obj):
        return obj.user.email if obj.user else 'System'
    
    @admin.display(description='Severity')
    def severity_display(self, obj):
        # Determine severity based on action keywords
        action_lower = obj.action.lower()
        if any(word in action_lower for word in ['delete', 'remove', 'fail']):
            return format_html('<span style="color: #dc3545; font-weight: bold;">High</span>')
        elif any(word in action_lower for word in ['login', 'logout', 'change']):
            return format_html('<span style="color: #ffc107;">Medium</span>')
        else:
            return format_html('<span style="color: #28a745;">Low</span>')


@admin.register(UserAudit)
class UserAuditAdmin(admin.ModelAdmin):
    list_display = (
        'user_email', 'action', 'get_performed_by',
        'created_at'
    )
    list_filter = ('action', 'created_at')
    search_fields = ('user__email', 'user__first_name', 'user__last_name', 'details')
    raw_id_fields = ('user', 'performed_by')
    ordering = ('-created_at',)
    date_hierarchy = 'created_at'
    readonly_fields = ('created_at',)
    
    fieldsets = (
        ('Audit Information', {
            'fields': ('user', 'action', 'performed_by')
        }),
        ('Details', {
            'fields': ('details',)
        }),
        ('Timestamp', {
            'fields': ('created_at',)
        }),
    )
    
    @admin.display(description='User Email', ordering='user__email')
    def user_email(self, obj):
        return obj.user.email
    
    @admin.display(description='Performed By', ordering='performed_by__email')
    def get_performed_by(self, obj):
        return obj.performed_by.email if obj.performed_by else 'System'


@admin.register(LoanAudit)
class LoanAuditAdmin(admin.ModelAdmin):
    list_display = (
        'loan_id', 'loan_user', 'action',
        'get_performed_by', 'created_at'
    )
    list_filter = ('action', 'created_at')
    search_fields = (
        'loan__id', 'loan__user__email',
        'performed_by__email', 'details'
    )
    raw_id_fields = ('loan', 'performed_by')
    ordering = ('-created_at',)
    date_hierarchy = 'created_at'
    readonly_fields = ('created_at',)
    
    fieldsets = (
        ('Loan Information', {
            'fields': ('loan', 'action', 'performed_by')
        }),
        ('Details', {
            'fields': ('details',)
        }),
        ('Timestamp', {
            'fields': ('created_at',)
        }),
    )
    
    @admin.display(description='Loan ID', ordering='loan__id')
    def loan_id(self, obj):
        return obj.loan.id
    
    @admin.display(description='Borrower', ordering='loan__user__email')
    def loan_user(self, obj):
        return obj.loan.user.email
    
    @admin.display(description='Performed By', ordering='performed_by__email')
    def get_performed_by(self, obj):
        return obj.performed_by.email if obj.performed_by else 'System'


@admin.register(AdminAudit)
class AdminAuditAdmin(admin.ModelAdmin):
    list_display = (
        'admin_email', 'action', 'get_performed_by',
        'created_at'
    )
    list_filter = ('action', 'created_at')
    search_fields = (
        'admin__email', 'admin__first_name', 'admin__last_name',
        'performed_by__email', 'details'
    )
    raw_id_fields = ('admin', 'performed_by')
    ordering = ('-created_at',)
    date_hierarchy = 'created_at'
    readonly_fields = ('created_at',)
    
    fieldsets = (
        ('Admin Information', {
            'fields': ('admin', 'action', 'performed_by')
        }),
        ('Details', {
            'fields': ('details',)
        }),
        ('Timestamp', {
            'fields': ('created_at',)
        }),
    )
    
    @admin.display(description='Admin Email', ordering='admin__email')
    def admin_email(self, obj):
        return obj.admin.email
    
    @admin.display(description='Performed By', ordering='performed_by__email')
    def get_performed_by(self, obj):
        return obj.performed_by.email if obj.performed_by else 'System'


@admin.register(SecurityAudit)
class SecurityAuditAdmin(admin.ModelAdmin):
    list_display = ('event_type', 'severity', 'user', 'resolved', 'created_at')
    list_filter = ('event_type', 'severity', 'resolved', 'created_at')
    search_fields = ('user__email', 'description', 'ip_address')
    raw_id_fields = ('user', 'resolved_by')
    ordering = ('-created_at',)
    readonly_fields = ('created_at',)
    
    actions = ['mark_resolved']
    
    def mark_resolved(self, request, queryset):
        count = 0
        for audit in queryset:
            if not audit.resolved:
                audit.mark_resolved(resolved_by=request.user)
                count += 1
        self.message_user(request, f'Marked {count} security audits as resolved.')
    mark_resolved.short_description = 'Mark selected audits as resolved'


@admin.register(PaymentAudit)
class PaymentAuditAdmin(admin.ModelAdmin):
    list_display = ('action', 'amount', 'transaction_reference', 'performed_by', 'created_at')
    list_filter = ('action', 'created_at')
    search_fields = ('transaction_reference', 'details', 'performed_by__email')
    raw_id_fields = ('payment', 'webhook', 'performed_by')
    ordering = ('-created_at',)
    readonly_fields = ('created_at',)


@admin.register(DocumentAudit)
class DocumentAuditAdmin(admin.ModelAdmin):
    list_display = ('action', 'document', 'previous_status', 'new_status', 'performed_by', 'created_at')
    list_filter = ('action', 'previous_status', 'new_status', 'created_at')
    search_fields = ('document__document_type', 'document__user__email', 'details')
    raw_id_fields = ('document', 'performed_by')
    ordering = ('-created_at',)
    readonly_fields = ('created_at',)


@admin.register(SystemAudit)
class SystemAuditAdmin(admin.ModelAdmin):
    list_display = ('action', 'component', 'success', 'performed_by', 'created_at')
    list_filter = ('action', 'success', 'created_at')
    search_fields = ('component', 'description', 'performed_by__email')
    raw_id_fields = ('performed_by',)
    ordering = ('-created_at',)
    readonly_fields = ('created_at',)


@admin.register(BackgroundTasksAudit)
class BackgroundTasksAuditAdmin(admin.ModelAdmin):
    list_display = ('task_name', 'status', 'user', 'execution_time_ms', 'started_at', 'completed_at', 'created_at')
    list_filter = ('status', 'task_name', 'created_at')
    search_fields = ('task_name', 'task_id', 'user__email', 'error_details')
    raw_id_fields = ('user',)
    ordering = ('-created_at',)
    readonly_fields = ('created_at', 'started_at', 'completed_at')
    
    fieldsets = (
        ('Task Information', {
            'fields': ('task_name', 'task_id', 'status', 'user')
        }),
        ('Execution Details', {
            'fields': ('parameters', 'result_summary', 'error_details', 'execution_time_ms')
        }),
        ('Timestamps', {
            'fields': ('started_at', 'completed_at', 'created_at')
        }),
    )
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('user')
