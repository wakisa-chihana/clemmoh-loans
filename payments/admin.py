from django.contrib import admin
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from .models import Payment, PaymentWebhook


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = (
        'get_loan_id', 'get_borrower', 'amount_display',
        'payment_method_display', 'status_display', 'payment_date'
    )
    list_filter = ('status', 'payment_method', 'payment_date')
    search_fields = (
        'loan__id', 'loan__user__email', 'transaction_id',
        'loan__user__first_name', 'loan__user__last_name'
    )
    raw_id_fields = ('loan',)
    ordering = ('-payment_date',)
    date_hierarchy = 'payment_date'
    readonly_fields = ('created_at',)
    
    fieldsets = (
        ('Payment Information', {
            'fields': ('loan', 'amount', 'payment_method')
        }),
        ('Transaction Details', {
            'fields': ('transaction_id', 'status', 'payment_date')
        }),
        ('Additional Information', {
            'fields': ('notes',)
        }),
        ('Metadata', {
            'fields': ('created_at',),
            'classes': ('collapse',)
        }),
    )
    
    actions = ['mark_as_completed', 'mark_as_pending']
    
    @admin.display(description='Loan ID', ordering='loan__id')
    def get_loan_id(self, obj):
        return obj.loan.id
    
    @admin.display(description='Borrower', ordering='loan__user__email')
    def get_borrower(self, obj):
        user = obj.loan.user
        return format_html(
            "{}<br><small style='color: #666;'>{}</small>",
            f"{user.first_name} {user.last_name}",
            user.email
        )
    
    @admin.display(description='Amount')
    def amount_display(self, obj):
        amount_str = f"{obj.amount:,.2f}"
        return format_html('<strong>MWK {}</strong>', amount_str)
    
    @admin.display(description='Payment Method')
    def payment_method_display(self, obj):
        if obj.payment_method:
            return obj.payment_method.title()
        return '-'
    
    @admin.display(description='Status')
    def status_display(self, obj):
        color_map = {
            'completed': '#28a745',
            'pending': '#ffc107',
            'failed': '#dc3545',
            'refunded': '#6c757d'
        }
        color = color_map.get(obj.status, '#6c757d')
        return format_html(
            '<span style="color: {}; font-weight: bold;">{}</span>',
            color, obj.status.title()
        )
    
    @admin.action(description='Mark selected payments as completed')
    def mark_as_completed(self, request, queryset):
        updated = queryset.update(status='completed')
        self.message_user(request, f"{updated} payments were marked as completed.")
    
    @admin.action(description='Mark selected payments as pending')
    def mark_as_pending(self, request, queryset):
        updated = queryset.update(status='pending')
        self.message_user(request, f"{updated} payments were marked as pending.")


@admin.register(PaymentWebhook)
class PaymentWebhookAdmin(admin.ModelAdmin):
    list_display = (
        'tx_ref', 'get_loan_display', 'amount_display',
        'status_display', 'event_type', 'processed',
        'created_at'
    )
    list_filter = (
        'status', 'event_type', 'processed', 'payment_method',
        'payment_channel', 'created_at'
    )
    search_fields = (
        'tx_ref', 'reference', 'customer_email',
        'customer_first_name', 'customer_last_name',
        'loan__id'
    )
    raw_id_fields = ('loan',)
    ordering = ('-created_at',)
    date_hierarchy = 'created_at'
    readonly_fields = (
        'created_at', 'created_at_gateway', 'updated_at_gateway',
        'completed_at', 'payload', 'signature'
    )
    
    fieldsets = (
        ('Basic Information', {
            'fields': ('loan', 'tx_ref', 'amount', 'currency', 'status')
        }),
        ('Payment Details', {
            'fields': (
                'payment_method', 'payment_channel', 'payment_type',
                'mode', 'gateway_response'
            )
        }),
        ('Financial Details', {
            'fields': ('fees', 'refunded_amount'),
            'classes': ('collapse',)
        }),
        ('Customer Information', {
            'fields': (
                'customer_email', 'customer_first_name',
                'customer_last_name', 'customer_phone'
            ),
            'classes': ('collapse',)
        }),
        ('Card Information', {
            'fields': ('card_number', 'card_expiry', 'card_brand'),
            'classes': ('collapse',)
        }),
        ('Processing Information', {
            'fields': (
                'event_type', 'processed', 'processing_errors',
                'attempts', 'reference', 'risk_score', 'ip_address'
            ),
            'classes': ('collapse',)
        }),
        ('Webhook Data', {
            'fields': ('payload', 'signature'),
            'classes': ('collapse',)
        }),
        ('Timestamps', {
            'fields': (
                'created_at_gateway', 'updated_at_gateway',
                'completed_at', 'created_at'
            ),
            'classes': ('collapse',)
        }),
        ('Additional Information', {
            'fields': ('metadata', 'logs', 'notes'),
            'classes': ('collapse',)
        }),
    )
    
    actions = ['mark_as_processed', 'mark_as_unprocessed']
    
    @admin.display(description='Loan', ordering='loan__id')
    def get_loan_display(self, obj):
        if obj.loan:
            return f"Loan #{obj.loan.id}"
        return 'No loan linked'
    
    @admin.display(description='Amount')
    def amount_display(self, obj):
        currency = obj.currency or 'USD'
        return f"{currency} {obj.amount:,.2f}"
    
    @admin.display(description='Status')
    def status_display(self, obj):
        color_map = {
            'successful': '#28a745',
            'pending': '#ffc107',
            'failed': '#dc3545',
            'cancelled': '#6c757d'
        }
        color = color_map.get(obj.status, '#6c757d')
        icon = '✓' if obj.processed else '⚠'
        return format_html(
            '<span style="color: {};">{} {}</span>',
            color, icon, obj.status.title()
        )
    
    @admin.action(description='Mark selected webhooks as processed')
    def mark_as_processed(self, request, queryset):
        updated = queryset.update(processed=True)
        self.message_user(request, f"{updated} webhooks were marked as processed.")
    
    @admin.action(description='Mark selected webhooks as unprocessed')
    def mark_as_unprocessed(self, request, queryset):
        updated = queryset.update(processed=False)
        self.message_user(request, f"{updated} webhooks were marked as unprocessed.")
