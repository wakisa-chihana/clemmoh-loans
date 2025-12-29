from django.contrib import admin
from django.utils.html import format_html
from django.urls import reverse
from django.utils.safestring import mark_safe
from django.utils import timezone
from django.contrib import messages as django_messages
from django import forms
from django.contrib.admin.views.decorators import staff_member_required
from .models import Loan, LoanSchedule, LoanPenalty, InterestRateCategory, InterestRateConfig, PenaltyConfiguration, ReschedulingConfiguration, LoanRescheduling, GracePeriodConfiguration
from messaging.models import LoanRejectionReason
from messaging.services.messaging_service import MessagingService


@staff_member_required
def penalty_scheduler_api(request):
    """API endpoint to get penalty scheduler information."""
    from django_celery_beat.models import PeriodicTask, CrontabSchedule
    from django.utils import timezone
    from django.http import JsonResponse

    try:
        # Find the penalty processing task
        task = PeriodicTask.objects.filter(
            task='loans.tasks.apply_daily_penalties_task'
        ).first()

        if task and task.enabled:
            # Get the schedule
            schedule = task.schedule
            if hasattr(schedule, 'minute') and hasattr(schedule, 'hour'):
                # It's a CrontabSchedule
                now = timezone.now()

                next_run = None
                schedule_type = "unknown"

                # Try to determine schedule type from crontab
                if schedule.hour == '13' and schedule.minute == '0':
                    # Daily at 1:00 PM
                    schedule_type = "daily at 13:00"
                    today_1pm = now.replace(hour=13, minute=0, second=0, microsecond=0)
                    if now < today_1pm:
                        next_run = today_1pm
                    else:
                        next_run = today_1pm + timezone.timedelta(days=1)
                elif schedule.minute == '*/300' or '300' in str(schedule.minute):
                    # Every 5 hours
                    schedule_type = "5-hour intervals"
                    # Calculate next 5-hour interval
                    current_hour = now.hour
                    next_5hour = ((current_hour // 5) + 1) * 5
                    if next_5hour >= 24:
                        next_5hour = 0
                        next_run = now.replace(hour=next_5hour, minute=0, second=0, microsecond=0) + timezone.timedelta(days=1)
                    else:
                        next_run = now.replace(hour=next_5hour, minute=0, second=0, microsecond=0)
                else:
                    # Fallback to interval calculation
                    schedule_type = "interval-based"
                    if hasattr(task, 'interval'):
                        interval = task.interval
                        if interval:
                            last_run = task.last_run_at or task.date_changed
                            if last_run:
                                next_run = last_run + interval
                                while next_run <= now:
                                    next_run = next_run + interval

                if next_run:
                    time_until = next_run - now
                    seconds_until = int(time_until.total_seconds())

                    return JsonResponse({
                        'next_run_time': next_run.isoformat(),
                        'time_until_next_run_seconds': max(0, seconds_until),
                        'schedule_type': schedule_type,
                        'current_time': now.isoformat(),
                        'task_enabled': True
                    })

        # Fallback to hardcoded schedule if task not found or disabled
        now = timezone.now()
        current_hour = now.hour
        current_minute = now.minute

        # Find next 5-hour interval (00:00, 05:00, 10:00, 15:00, 20:00)
        next_5hour = ((current_hour // 5) + 1) * 5
        next_date = now

        if next_5hour >= 24:
            next_5hour = 0
            next_date = now + timezone.timedelta(days=1)

        next_run_time = next_date.replace(hour=next_5hour, minute=0, second=0, microsecond=0)

        # Also check if it's time for daily 1:00 PM run
        today_1pm = now.replace(hour=13, minute=0, second=0, microsecond=0)
        if now < today_1pm:
            daily_run = today_1pm
        else:
            daily_run = today_1pm + timezone.timedelta(days=1)

        # Use the earlier of the two
        if daily_run < next_run_time:
            next_run_time = daily_run
            schedule_type = "5-hour intervals + daily at 13:00"
        else:
            schedule_type = "5-hour intervals + daily at 13:00"

        time_until = next_run_time - now
        seconds_until = int(time_until.total_seconds())

        return JsonResponse({
            'next_run_time': next_run_time.isoformat(),
            'time_until_next_run_seconds': max(0, seconds_until),
            'schedule_type': schedule_type,
            'current_time': now.isoformat(),
            'task_enabled': task.enabled if task else False
        })

    except Exception as e:
        # Complete fallback
        now = timezone.now()
        next_run_time = now.replace(hour=13, minute=0, second=0, microsecond=0)
        if now >= next_run_time:
            next_run_time = next_run_time + timezone.timedelta(days=1)

        time_until = next_run_time - now
        seconds_until = int(time_until.total_seconds())

        return JsonResponse({
            'next_run_time': next_run_time.isoformat(),
            'time_until_next_run_seconds': max(0, seconds_until),
            'schedule_type': "fallback - daily at 13:00",
            'current_time': now.isoformat(),
            'error': str(e)
        })


@staff_member_required
def penalty_logs_api(request):
    """API endpoint to get penalty processing logs."""
    from django.http import JsonResponse
    from django.core.paginator import Paginator
    from logs.models import ActivityLog
    from django.utils import timezone

    try:
        # Get query parameters
        page = int(request.GET.get('page', 1))
        per_page = int(request.GET.get('per_page', 5))

        # Filter logs for penalty-related actions from the last 24 hours
        yesterday = timezone.now() - timezone.timedelta(days=1)
        penalty_logs = ActivityLog.objects.filter(
            action__in=[
                'automated_penalty_execution',
                'automated_penalty_completed',
                'manual_penalty_execution',
                'manual_penalty_error',
                'penalty_processing_started',
                'penalty_processing_completed',
                'penalty_processing_error'
            ],
            created_at__gte=yesterday
        ).select_related('user').order_by('-created_at')

        # Paginate results
        paginator = Paginator(penalty_logs, per_page)
        page_obj = paginator.get_page(page)

        # Format logs for API response
        logs_data = []
        for log in page_obj:
            logs_data.append({
                'id': log.id,
                'created_at': log.created_at.isoformat(),
                'action': log.action,
                'description': log.description,
                'user': log.user.username if log.user else 'system',
                'metadata': log.metadata or {}
            })

        return JsonResponse({
            'logs': logs_data,
            'total_count': paginator.count,
            'page': page,
            'total_pages': paginator.num_pages,
            'has_next': page_obj.has_next(),
            'has_previous': page_obj.has_previous()
        })

    except Exception as e:
        return JsonResponse({
            'error': f'Failed to retrieve penalty logs: {str(e)}'
        }, status=500)


class LoanRejectionForm(forms.Form):
    rejection_reason = forms.ModelChoiceField(
        queryset=LoanRejectionReason.objects.filter(is_active=True),
        empty_label="Select a rejection reason",
        widget=forms.Select(attrs={'class': 'form-control'}),
        label="Rejection Reason"
    )
    custom_reason = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
        label="Custom Reason (optional)",
        help_text="If no predefined reason fits, provide a custom explanation"
    )


class LoanScheduleInline(admin.TabularInline):
    model = LoanSchedule
    extra = 0
    readonly_fields = ('due_date', 'total_due')
    fields = ('due_date', 'total_due', 'paid')
    can_delete = False


class LoanPenaltyInline(admin.TabularInline):
    model = LoanPenalty
    extra = 0
    readonly_fields = ('penalty_date', 'penalty_amount')
    fields = ('penalty_date', 'penalty_amount', 'reason')


@admin.register(InterestRateCategory)
class InterestRateCategoryAdmin(admin.ModelAdmin):
    list_display = ('label', 'key', 'amount_range', 'is_active', 'config_count')
    list_filter = ('is_active',)
    search_fields = ('label', 'key')
    ordering = ('min_amount',)
    readonly_fields = ('config_count',)
    
    fieldsets = (
        ('Category Information', {
            'fields': ('label', 'key')
        }),
        ('Amount Range', {
            'fields': ('min_amount', 'max_amount')
        }),
        ('Status', {
            'fields': ('is_active',)
        }),
        ('Statistics', {
            'fields': ('config_count',),
            'classes': ('collapse',)
        }),
    )
    
    @admin.display(description='Amount Range')
    def amount_range(self, obj):
        return f"MWK {obj.min_amount:,.2f} - MWK {obj.max_amount:,.2f}"
    
    @admin.display(description='Configurations')
    def config_count(self, obj):
        return obj.rate_configs.count()


@admin.register(InterestRateConfig)
class InterestRateConfigAdmin(admin.ModelAdmin):
    list_display = (
        'category', 'duration_weeks', 'interest_rate_display',
        'effective_period', 'is_active', 'created_by'
    )
    list_filter = ('is_active', 'category', 'duration_weeks', 'effective_from')
    search_fields = ('category__label', 'category__key')
    raw_id_fields = ('category', 'created_by')
    ordering = ('-effective_from',)
    date_hierarchy = 'effective_from'
    readonly_fields = ('created_at',)
    
    fieldsets = (
        ('Configuration Details', {
            'fields': ('category', 'duration_weeks', 'interest_rate')
        }),
        ('Effective Period', {
            'fields': ('effective_from', 'effective_to')
        }),
        ('Status', {
            'fields': ('is_active',)
        }),
        ('Metadata', {
            'fields': ('created_by', 'created_at'),
            'classes': ('collapse',)
        }),
    )
    
    @admin.display(description='Interest Rate')
    def interest_rate_display(self, obj):
        return f"{obj.interest_rate:.2f}%"
    
    @admin.display(description='Effective Period')
    def effective_period(self, obj):
        if obj.effective_to:
            return f"{obj.effective_from} to {obj.effective_to}"
        return f"From {obj.effective_from}"


@admin.register(Loan)
class LoanAdmin(admin.ModelAdmin):
    inlines = (LoanScheduleInline, LoanPenaltyInline)
    list_display = (
        'id', 'application_id', 'user_email', 'amount_display', 'status_display',
        'current_interest_rate', 'branch', 'applied_at', 'days_since_application'
    )
    list_filter = ('status', 'branch', 'applied_at', 'approved_at', 'current_interest_rate')
    search_fields = (
        'user__email', 'user__first_name', 'user__last_name',
        'id_number', 'phone', 'application_id', 'first_name', 'last_name', 'email'
    )
    raw_id_fields = ('user', 'admin', 'branch')
    ordering = ('-applied_at',)
    date_hierarchy = 'applied_at'
    readonly_fields = (
        'id', 'applied_at', 'approved_at', 'days_since_application',
        'total_penalties', 'payment_progress', 'application_id'
    )
    
    fieldsets = (
        ('Loan Information', {
            'fields': ('user', 'amount', 'current_duration_weeks', 'current_interest_rate')
        }),
        ('Personal Details', {
            'fields': ('first_name', 'last_name', 'email', 'id_number', 'phone')
        }),
        ('Employment Information', {
            'fields': ('employment_status', 'monthly_income', 'loan_purpose')
        }),
        ('Loan Processing', {
            'fields': ('admin', 'branch', 'status', 'rejection_reason')
        }),
        ('Payment Tracking', {
            'fields': ('amount_paid', 'remaining_balance', 'base_repayment_amount', 'total_repayment_due'),
            'classes': ('collapse',)
        }),
        ('Important Dates', {
            'fields': ('applied_at', 'approved_at', 'due_date', 'grace_period_days'),
            'classes': ('collapse',)
        }),
        ('Document Information', {
            'fields': ('collateral_documents_name', 'signed_application_form_name'),
            'classes': ('collapse',)
        }),
        ('Payment Integration', {
            'fields': ('payment_transaction_id', 'payment_status', 'payment_gateway'),
            'classes': ('collapse',)
        }),
        ('Statistics', {
            'fields': ('total_penalties', 'payment_progress', 'days_overdue'),
            'classes': ('collapse',)
        }),
    )
    
    actions = ['approve_loans', 'reject_loans_with_reason', 'mark_under_review', 'apply_penalties_to_all_loans']
    
    @admin.display(description='User Email', ordering='user__email')
    def user_email(self, obj):
        return obj.user.email
    
    @admin.display(description='Amount')
    def amount_display(self, obj):
        return f"MWK {obj.amount:,.2f}"
    
    @admin.display(description='Status')
    def status_display(self, obj):
        color_map = {
            'pending': '#ffc107',
            'under_review': '#17a2b8',
            'approved': '#28a745',
            'rejected': '#dc3545',
            'disbursed': '#007bff',
            'completed': '#6c757d'
        }
        color = color_map.get(obj.status, '#6c757d')
        return format_html(
            '<span style="color: {}; font-weight: bold;">{}</span>',
            color, obj.status.title()
        )
    
    @admin.display(description='Days Since Application')
    def days_since_application(self, obj):
        from django.utils import timezone
        delta = timezone.now() - obj.applied_at
        return f"{delta.days} days"
    
    @admin.display(description='Total Penalties')
    def total_penalties(self, obj):
        # Use the model field directly since penalties are tracked there
        return f"MWK {obj.total_penalties:,.2f}"
    
    @admin.display(description='Payment Progress')
    def payment_progress(self, obj):
        if obj.total_repayment_due > 0:
            progress = (obj.amount_paid / obj.total_repayment_due) * 100
            return f"{progress:.1f}%"
        return "0%"
    
    @admin.action(description='Approve selected loans')
    def approve_loans(self, request, queryset):
        from loans.services.penalty_rescheduling_service import PenaltyReschedulingService
        from notifications.models import Notification
        
        approved_count = 0
        for loan in queryset.filter(status='pending'):
            # Update loan status
            loan.status = 'approved'
            loan.admin = request.user
            loan.approved_at = timezone.now()
            # Set due date to the end of the loan term
            loan.due_date = loan.approved_at.date() + timezone.timedelta(weeks=loan.current_duration_weeks)
            loan.save(update_fields=['status', 'admin', 'approved_at', 'due_date'])
            
            # Generate loan repayment schedule
            schedule_generated = PenaltyReschedulingService.generate_loan_schedule(loan)
            if schedule_generated:
                approved_count += 1
            else:
                # If schedule generation fails, still count as approved but log the issue
                approved_count += 1
                print(f"Warning: Failed to generate schedule for loan {loan.id}")
            
            # Send notification to user
            Notification.objects.create(
                user=loan.user,
                message=f'Congratulations! Your loan application for MWK {loan.amount:,.2f} has been approved. Your loan #{loan.id} is now active with a due date of {loan.due_date.strftime("%B %d, %Y")}.',
                type='loan_approved'
            )
    
    @admin.action(description='Reject selected loans')
    def reject_loans_with_reason(self, request, queryset):
        from notifications.models import Notification
        # For now, use the first active rejection reason as default
        # In a real implementation, you'd want a form to select the reason
        default_reason = LoanRejectionReason.objects.filter(is_active=True).first()
        
        if not default_reason:
            self.message_user(request, "No active rejection reasons found. Please create rejection reasons first.", level='error')
            return
        
        updated_count = 0
        for loan in queryset.filter(status__in=['pending', 'under_review']):
            # Update loan status and rejection details
            loan.status = 'rejected'
            loan.admin = request.user
            loan.rejection_reason = default_reason.message_template  # Store the template as reason
            loan.rejected_at = timezone.now()
            loan.save(update_fields=['status', 'admin', 'rejection_reason', 'rejected_at'])
            
            # Send rejection message
            try:
                MessagingService.send_loan_rejection_message(loan, default_reason)
            except Exception as e:
                # Log error but don't fail the rejection
                print(f"Failed to send rejection message for loan {loan.id}: {e}")
            
            # Send notification to user
            Notification.objects.create(
                user=loan.user,
                message=f'We regret to inform you that your loan application for MWK {loan.amount:,.2f} has been rejected. Reason: {loan.rejection_reason}',
                type='loan_rejected'
            )
            
            updated_count += 1
        
        self.message_user(request, f"{updated_count} loans were rejected and rejection messages sent.")
    
    @admin.action(description='Mark selected loans as under review')
    def mark_under_review(self, request, queryset):
        updated = queryset.filter(status='pending').update(
            status='under_review',
            admin=request.user
        )
        self.message_user(request, f"{updated} loans were marked as under review.")
    
    @admin.action(description='Apply penalties to all eligible loans')
    def apply_penalties_to_all_loans(self, request, queryset):
        from loans.services.penalty_rescheduling_service import PenaltyReschedulingService
        
        # Apply penalties to all eligible loans (not just selected ones)
        result = PenaltyReschedulingService.apply_daily_penalties()
        
        penalties_count = len(result['penalties_applied'])
        reschedulings_count = len(result['reschedulings_triggered'])
        analysis = result['analysis']
        
        message = f"Penalty application completed. Processed {analysis['total_loans_checked']} loans. "
        message += f"Applied penalties to {penalties_count} loans, triggered rescheduling for {reschedulings_count} loans."
        
        if penalties_count > 0:
            message += f" Total penalty amount: MWK {sum(amount for _, amount in result['penalties_applied']):,.2f}"
        
        self.message_user(request, message, level='success')


@admin.register(LoanSchedule)
class LoanScheduleAdmin(admin.ModelAdmin):
    list_display = (
        'loan_id', 'loan_user', 'due_date', 'total_due_display',
        'paid_status', 'days_overdue'
    )
    list_filter = ('paid', 'due_date')
    search_fields = ('loan__id', 'loan__user__email')
    raw_id_fields = ('loan',)
    ordering = ('-due_date',)
    date_hierarchy = 'due_date'
    readonly_fields = ('id', 'days_overdue')
    
    @admin.display(description='Loan ID', ordering='loan__id')
    def loan_id(self, obj):
        return obj.loan.id
    
    @admin.display(description='Borrower', ordering='loan__user__email')
    def loan_user(self, obj):
        return obj.loan.user.email
    
    @admin.display(description='Total Due')
    def total_due_display(self, obj):
        return f"MWK {obj.total_due:,.2f}"
    
    @admin.display(description='Status')
    def paid_status(self, obj):
        if obj.paid:
            return format_html('<span style="color: #28a745;">✓ Paid</span>')
        else:
            from django.utils import timezone
            if obj.due_date < timezone.now().date():
                return format_html('<span style="color: #dc3545;">⚠ Overdue</span>')
            return format_html('<span style="color: #ffc107;">⏳ Pending</span>')
    
    @admin.display(description='Days Overdue')
    def days_overdue(self, obj):
        if not obj.paid:
            from django.utils import timezone
            today = timezone.now().date()
            if obj.due_date < today:
                days_overdue = (today - obj.due_date).days
                return f"{days_overdue} days"
        return "N/A"


@admin.register(LoanPenalty)
class LoanPenaltyAdmin(admin.ModelAdmin):
    list_display = (
        'loan_id', 'loan_user', 'penalty_date',
        'penalty_amount_display', 'reason'
    )
    list_filter = ('penalty_date',)
    search_fields = ('loan__id', 'loan__user__email', 'reason')
    raw_id_fields = ('loan',)
    ordering = ('-penalty_date',)
    date_hierarchy = 'penalty_date'
    readonly_fields = ('id',)
    
    @admin.display(description='Loan ID', ordering='loan__id')
    def loan_id(self, obj):
        return obj.loan.id
    
    @admin.display(description='Borrower', ordering='loan__user__email')
    def loan_user(self, obj):
        return obj.loan.user.email
    
    @admin.display(description='Penalty Amount')
    def penalty_amount_display(self, obj):
        return f"MWK {obj.penalty_amount:,.2f}"


@admin.register(PenaltyConfiguration)
class PenaltyConfigurationAdmin(admin.ModelAdmin):
    list_display = ('day_overdue', 'penalty_type', 'penalty_value_display', 'is_active', 'effective_from', 'effective_to')
    list_filter = ('penalty_type', 'is_active', 'effective_from')
    search_fields = ('day_overdue', 'notes')
    ordering = ('day_overdue', '-effective_from')
    readonly_fields = ('id',)
    
    @admin.display(description='Penalty Value')
    def penalty_value_display(self, obj):
        if obj.penalty_type == 'percentage':
            return f"{obj.penalty_value}%"
        else:
            return f"MWK {obj.penalty_value:,.2f}"


@admin.register(ReschedulingConfiguration)
class ReschedulingConfigurationAdmin(admin.ModelAdmin):
    list_display = ('max_penalty_days_display', 'extension_weeks', 'is_active', 'effective_from', 'effective_to')
    list_filter = ('is_active', 'effective_from')
    search_fields = ('notes',)
    ordering = ('-effective_from',)
    readonly_fields = ('id',)
    
    @admin.display(description='Max Penalty Days')
    def max_penalty_days_display(self, obj):
        max_days = obj.get_max_penalty_days()
        return max_days if max_days else 'Not configured'


@admin.register(GracePeriodConfiguration)
class GracePeriodConfigurationAdmin(admin.ModelAdmin):
    list_display = ('grace_period_days', 'is_active', 'effective_from', 'effective_to')
    list_filter = ('is_active', 'effective_from')
    search_fields = ('notes',)
    ordering = ('-effective_from',)
    readonly_fields = ('id',)


@admin.register(LoanRescheduling)
class LoanReschedulingAdmin(admin.ModelAdmin):
    list_display = ('loan_id', 'rescheduled_at', 'previous_due_date', 'new_due_date', 'outstanding_balance_display', 'extension_weeks')
    list_filter = ('rescheduled_at',)
    search_fields = ('loan__id', 'reason')
    raw_id_fields = ('loan',)
    ordering = ('-rescheduled_at',)
    date_hierarchy = 'rescheduled_at'
    readonly_fields = ('id',)

    @admin.display(description='Loan ID', ordering='loan__id')
    def loan_id(self, obj):
        return obj.loan.id

    @admin.display(description='Outstanding Balance')
    def outstanding_balance_display(self, obj):
        return f"MWK {obj.outstanding_balance:,.2f}"


# Custom admin view for manual penalty processing
from django.urls import path
from django.shortcuts import render, redirect
from django.contrib.admin.views.decorators import staff_member_required
from django.utils.decorators import method_decorator
from django.views import View
from loans.services.penalty_rescheduling_service import PenaltyReschedulingService
from logs.utils import log_activity


@staff_member_required
def penalty_scheduler_api(request):
    """API endpoint to get penalty scheduler information."""
    from django_celery_beat.models import PeriodicTask, CrontabSchedule
    from django.utils import timezone
    from django.http import JsonResponse

    try:
        # Find the penalty processing task
        task = PeriodicTask.objects.filter(
            task='loans.tasks.apply_daily_penalties_task'
        ).first()

        if task and task.enabled:
            # Get the schedule
            schedule = task.schedule
            if hasattr(schedule, 'minute') and hasattr(schedule, 'hour'):
                # It's a CrontabSchedule
                now = timezone.now()

                next_run = None
                schedule_type = "unknown"

                # Try to determine schedule type from crontab
                if schedule.hour == '13' and schedule.minute == '0':
                    # Daily at 1:00 PM
                    schedule_type = "daily at 13:00"
                    today_1pm = now.replace(hour=13, minute=0, second=0, microsecond=0)
                    if now < today_1pm:
                        next_run = today_1pm
                    else:
                        next_run = today_1pm + timezone.timedelta(days=1)
                elif schedule.minute == '*/300' or '300' in str(schedule.minute):
                    # Every 5 hours
                    schedule_type = "5-hour intervals"
                    # Calculate next 5-hour interval
                    current_hour = now.hour
                    next_5hour = ((current_hour // 5) + 1) * 5
                    if next_5hour >= 24:
                        next_5hour = 0
                        next_run = now.replace(hour=next_5hour, minute=0, second=0, microsecond=0) + timezone.timedelta(days=1)
                    else:
                        next_run = now.replace(hour=next_5hour, minute=0, second=0, microsecond=0)
                else:
                    # Fallback to interval calculation
                    schedule_type = "interval-based"
                    if hasattr(task, 'interval'):
                        interval = task.interval
                        if interval:
                            last_run = task.last_run_at or task.date_changed
                            if last_run:
                                next_run = last_run + interval
                                while next_run <= now:
                                    next_run = next_run + interval

                if next_run:
                    time_until = next_run - now
                    seconds_until = int(time_until.total_seconds())

                    return JsonResponse({
                        'next_run_time': next_run.isoformat(),
                        'time_until_next_run_seconds': max(0, seconds_until),
                        'schedule_type': schedule_type,
                        'current_time': now.isoformat(),
                        'task_enabled': True
                    })

        # Fallback to hardcoded schedule if task not found or disabled
        now = timezone.now()
        current_hour = now.hour
        current_minute = now.minute

        # Find next 5-hour interval (00:00, 05:00, 10:00, 15:00, 20:00)
        next_5hour = ((current_hour // 5) + 1) * 5
        next_date = now

        if next_5hour >= 24:
            next_5hour = 0
            next_date = now + timezone.timedelta(days=1)

        next_run_time = next_date.replace(hour=next_5hour, minute=0, second=0, microsecond=0)

        # Also check if it's time for daily 1:00 PM run
        today_1pm = now.replace(hour=13, minute=0, second=0, microsecond=0)
        if now < today_1pm:
            daily_run = today_1pm
        else:
            daily_run = today_1pm + timezone.timedelta(days=1)

        # Use the earlier of the two
        if daily_run < next_run_time:
            next_run_time = daily_run
            schedule_type = "5-hour intervals + daily at 13:00"
        else:
            schedule_type = "5-hour intervals + daily at 13:00"

        time_until = next_run_time - now
        seconds_until = int(time_until.total_seconds())

        return JsonResponse({
            'next_run_time': next_run_time.isoformat(),
            'time_until_next_run_seconds': max(0, seconds_until),
            'schedule_type': schedule_type,
            'current_time': now.isoformat(),
            'task_enabled': task.enabled if task else False
        })

    except Exception as e:
        # Complete fallback
        now = timezone.now()
        next_run_time = now.replace(hour=13, minute=0, second=0, microsecond=0)
        if now >= next_run_time:
            next_run_time = next_run_time + timezone.timedelta(days=1)

        time_until = next_run_time - now
        seconds_until = int(time_until.total_seconds())

        return JsonResponse({
            'next_run_time': next_run_time.isoformat(),
            'time_until_next_run_seconds': max(0, seconds_until),
            'schedule_type': "fallback - daily at 13:00",
            'current_time': now.isoformat(),
            'error': str(e)
        })


@method_decorator(staff_member_required, name='dispatch')
class PenaltyProcessingView(View):
    """
    Custom admin view for manual penalty processing.
    Allows administrators to manually trigger penalty application from Django admin.
    """

    def get(self, request):
        """Display the penalty processing form."""
        # Clear any previous results when loading the page
        if 'penalty_results' in request.session:
            del request.session['penalty_results']

        context = {
            'title': 'Manual Penalty Processing',
            'opts': {
                'app_label': 'loans',
                'model_name': 'penaltyprocessing',
                'verbose_name': 'Penalty Processing',
                'verbose_name_plural': 'Penalty Processing',
            },
            'has_permission': request.user.is_staff,
            'site_header': 'Clemmoh Loans Administration',
            'site_title': 'Clemmoh Loans',
        }
        return render(request, 'admin/loans/penalty_processing.html', context)

    def post(self, request):
        """Process the penalty application request."""
        action = request.POST.get('action')

        if action == 'apply_penalties':
            try:
                # Log the manual execution
                log_activity(
                    action='manual_penalty_execution',
                    description=f'Manual penalty processing initiated by {request.user.username}',
                    user=request.user,
                    metadata={
                        'executed_by': request.user.username,
                        'user_id': request.user.id,
                        'source': 'django_admin'
                    }
                )

                # Execute penalty processing
                result = PenaltyReschedulingService.apply_daily_penalties()

                penalties_count = len(result['penalties_applied'])
                reschedulings_count = len(result['reschedulings_triggered'])
                analysis = result['analysis']
                success_rate = result.get('success_rate', 100)
                processing_errors = result.get('processing_errors', [])

                # Prepare success message
                if success_rate == 100:
                    message = f"✅ Successfully processed penalties for {analysis['total_loans_checked']} loans. Applied {penalties_count} penalties and triggered {reschedulings_count} reschedulings."
                else:
                    message = f"⚠️ Processing completed with {success_rate:.1f}% success rate. {len(processing_errors)} errors occurred. Applied {penalties_count} penalties and triggered {reschedulings_count} reschedulings."

                # Add detailed results to session for display
                request.session['penalty_results'] = {
                    'success': success_rate >= 90,
                    'message': message,
                    'details': {
                        'total_loans_checked': analysis['total_loans_checked'],
                        'loans_checked': analysis.get('loans_checked', []),
                        'penalties_applied': penalties_count,
                        'reschedulings_triggered': reschedulings_count,
                        'loans_with_penalties': len(analysis['loans_with_penalties']),
                        'loans_rescheduled': len(analysis['loans_rescheduled']),
                        'loans_skipped': len(analysis['loans_skipped']),
                        'processing_errors': len(processing_errors),
                        'success_rate': success_rate
                    },
                    'penalties_list': result['penalties_applied'][:10],  # First 10 penalties
                    'reschedulings_list': result['reschedulings_triggered'][:10],  # First 10 reschedulings
                    'errors_list': [{'loan_id': e['loan_id'], 'error': e['error']} for e in processing_errors[:5]]  # First 5 errors
                }

                django_messages.success(request, message)

            except Exception as e:
                error_msg = f"❌ Error during penalty processing: {str(e)}"
                django_messages.error(request, error_msg)

                log_activity(
                    action='manual_penalty_error',
                    description=f'Manual penalty processing failed: {str(e)}',
                    user=request.user,
                    metadata={
                        'executed_by': request.user.username,
                        'error': str(e),
                        'error_type': type(e).__name__,
                        'source': 'django_admin'
                    }
                )

        return redirect('admin:penalty_processing')


# Create a custom admin site for penalty processing
class PenaltyProcessingAdminSite(admin.AdminSite):
    site_header = "Clemmoh Loans - Penalty Processing"
    site_title = "Penalty Processing"
    index_title = "Manual Penalty Processing"

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path('penalty-processing/', PenaltyProcessingView.as_view(), name='penalty_processing'),
        ]
        return custom_urls + urls


# Create the penalty processing admin site
penalty_admin_site = PenaltyProcessingAdminSite(name='penalty_admin')


# Register the penalty processing view in the main admin
# We'll add it to the existing admin URLs
from django.urls import include

# Note: This would need to be added to your main urls.py
# path('admin/penalty/', include(penalty_admin_site.urls)),
