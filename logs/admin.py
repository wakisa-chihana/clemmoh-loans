from django.contrib import admin
from .models import (
    UserAudit, LoanAudit, AdminAudit, 
    PaymentAudit, DocumentAudit, 
    BackgroundTasksAudit
)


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


@admin.register(BackgroundTasksAudit)
class BackgroundTasksAuditAdmin(admin.ModelAdmin):
    list_display = ('task_name', 'status', 'user', 'execution_time_ms', 'started_at', 'completed_at', 'created_at')
    list_filter = ('status', 'task_name', 'created_at')
    search_fields = ('task_name', 'task_id', 'user__email', 'error_details')
    raw_id_fields = ('user',)
    ordering = ('-created_at',)
    readonly_fields = ('created_at',)