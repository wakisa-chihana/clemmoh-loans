from django.urls import path
from . import views as loan_views
from . import monitoring as monitoring_views

# Using this module for all loans-related links
app_name = 'loans'

urlpatterns = [
	# User dashboard and actions
	path('my-loans/', loan_views.my_loans, name='my_loans'),
	path('my-loans/loan-details/<int:loan_id>/', loan_views.loan_details, name='loan_details'),
	path('my-loans/unsubmit/<int:loan_id>/', loan_views.delete_pending_loan, name='delete_pending_loan'),
	path('my-loans/apply-loan', loan_views.apply_loan, name='apply_loan'),
	path('my-loans/loan-calculator', loan_views.loan_calculator, name='loan_calculator'),

	# Document downloads
	path('<int:loan_id>/download/<str:document_type>/', loan_views.download_document, name='download_document'),

	# Calculator APIs used by the front-end
	path('api/loans/durations', loan_views.api_get_durations, name='api_get_durations'),
	path('api/loans/calculate', loan_views.api_calculate_loan, name='api_calculate_loan'),

	# Admin API endpoints for loan management
	path('api/admin/loans/', loan_views.api_admin_loans, name='api_admin_loans'),
	path('api/admin/loan-details/<int:loan_id>/', loan_views.api_admin_loan_details, name='api_admin_loan_details'),
	path('api/admin/branches/', loan_views.api_admin_branches, name='api_admin_branches'),
	path('api/admin/loans/<int:loan_id>/action/', loan_views.api_admin_loan_action, name='api_admin_loan_action'),

	# Monitoring and health check endpoints
	path('api/health/penalties/', monitoring_views.health_check_penalties, name='health_check_penalties'),
	path('api/metrics/penalties/', monitoring_views.penalty_metrics, name='penalty_metrics'),
	path('api/health/celery/', monitoring_views.celery_worker_status, name='celery_worker_status'),
]

