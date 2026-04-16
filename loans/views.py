from django.shortcuts import render, get_object_or_404, redirect
from django.http import HttpResponseForbidden, JsonResponse
from django.contrib import messages
from django.utils import timezone
from django.db.models import Max, Q, Sum, Avg, Count
from django.db.models.functions import TruncMonth
from django.views.decorators.http import require_http_methods
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator, PageNotAnInteger, EmptyPage
from .models import Loan, LoanSchedule, LoanCommission
from loans.services.loan_calculator import LoanCalculator
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from django.conf import settings
from django.urls import reverse
from users.models import Branch, AdminProfile
from payments.models import Payment, PaymentWebhook
import os, json
from messaging.services.messaging_service import MessagingService
from messaging.models import LoanRejectionReason
from users.email_utils import send_loan_application_confirmation_email, send_loan_application_admin_notification_email, send_loan_approval_email, send_loan_rejection_email
from users.models import AdminProfile

try:
	from logs.utils import log_activity
except Exception:
	# Activity logging should never break core flows.
	def log_activity(*args, **kwargs):
		return None


def loan_details(request, loan_id):
	"""Display full details for a single loan.

	Access is allowed for the loan owner only. Admins are redirected to admin loan page.
	"""
	# Prevent admin access to user pages - redirect to admin dashboard
	if request.user.is_staff or request.user.is_superuser:
		return redirect('/system-admin/loans/')
	
	# Fetch base loan first; related collections are loaded in capped querysets below
	# to avoid large prefetch payloads that can cause request timeouts.
	loan = get_object_or_404(
		Loan.objects.select_related('user', 'branch', 'admin'),
		pk=loan_id,
	)

	# Cap related datasets to keep page rendering responsive on large histories.
	schedules_qs = loan.schedules.all().order_by('due_date')[:260]
	penalties_qs = loan.penalties.all().order_by('-penalty_date')[:200]
	payments_qs = loan.payments.all().order_by('-payment_date')[:300]
	audits_qs = loan.audits.select_related('performed_by').all().order_by('-created_at')[:200]
	
	# No refresh needed - all data already loaded from optimized query

	# Permission: only the loan owner can view their loan
	user = getattr(request, 'user', None)
	if not user or (not user.is_authenticated):
		return redirect(f"{reverse('users:login')}?next={request.get_full_path()}")

	if loan.user_id != user.id:
		return HttpResponseForbidden('You do not have permission to view this loan')

	# Prepare schedules: use saved schedules if present, otherwise generate a preview
	saved_schedules = list(schedules_qs)
	schedules = []
	for sch in saved_schedules:
		schedules.append({
			'due_date': sch.due_date.isoformat() if sch.due_date else None,
			'principal_due': float(sch.principal_due),
			'interest_due': float(sch.interest_due),
			'penalties_due': float(sch.penalties_due),
			'paid': sch.paid,
			'paid_at': sch.paid_at.isoformat() if sch.paid_at else None,
			'payment_amount': float(sch.payment_amount),
			'total_due': float(sch.total_due),
		})
	schedules_generated = False
	if not saved_schedules:
		# Build an in-memory schedule preview using stored values only.
		# Avoid running calculator logic on page load to prevent slow/hanging requests.
		try:
			weeks = int(getattr(loan, 'current_duration_weeks', None) or getattr(loan, 'original_duration_weeks', None) or 0)
			if 0 < weeks <= 260:
				total_interest = float(getattr(loan, 'total_interest', 0) or 0)
				principal_per_week = float(loan.amount) / weeks if weeks else 0.0
				interest_per_week = total_interest / weeks if weeks else 0.0

				schedules = []
				start_date = (loan.applied_at.date() if hasattr(loan, 'applied_at') and loan.applied_at else None)
				for i in range(weeks):
					due_date = (start_date + timedelta(weeks=i)) if start_date else None
					schedules.append({
						'due_date': due_date.isoformat() if due_date else None,
						'principal_due': principal_per_week,
						'interest_due': interest_per_week,
						'penalties_due': 0.0,
						'paid': False,
						'paid_at': None,
						'payment_amount': 0.0,
						'total_due': principal_per_week + interest_per_week,
					})
				schedules_generated = True
		except Exception:
			schedules = []

	# Prepare payments
	payments = []
	for payment in payments_qs:
		payments.append({
			'payment_id': payment.pk,
			'amount': float(payment.amount),
			'payment_date': payment.payment_date.isoformat(),
			'payment_method': payment.payment_method,
			'transaction_id': payment.transaction_id,
			'status': payment.status,
		})

	# Compute displayable weekly and monthly payments (prefer stored values, fall back to calculator/derived)
	def safe_decimal(v):
		try:
			return Decimal(v) if v is not None else None
		except (InvalidOperation, TypeError):
			return None

	weekly_display = None
	monthly_display = None

	# Prefer explicit field `weekly_payment` if present
	wp = safe_decimal(getattr(loan, 'weekly_payment', None))
	if wp and wp > 0:
		weekly_display = float(wp)
	else:
		# Use total_repayment_due / weeks if available
		tot = safe_decimal(getattr(loan, 'total_repayment_due', None))
		weeks = getattr(loan, 'current_duration_weeks', None) or getattr(loan, 'original_duration_weeks', None)
		try:
			weeks = int(weeks) if weeks is not None else None
		except Exception:
			weeks = None
		if tot and weeks and weeks > 0:
			weekly_display = float((tot / Decimal(weeks)).quantize(Decimal('0.01')))
		else:
			weekly_display = None

	# Monthly approximation: weekly * 4.33 (avg weeks/month)
	if weekly_display is not None:
		monthly_display = float(Decimal(str(weekly_display)) * Decimal('4.33'))

	# If we still don't have a monthly_display, try to derive it from total_repayment_due and duration
	if monthly_display is None:
		tot = safe_decimal(getattr(loan, 'total_repayment_due', None))
		weeks = getattr(loan, 'current_duration_weeks', None) or getattr(loan, 'original_duration_weeks', None)
		try:
			weeks = int(weeks) if weeks is not None else None
		except Exception:
			weeks = None
		if tot and weeks and weeks > 0:
			try:
				weekly_from_tot = float((tot / Decimal(weeks)).quantize(Decimal('0.01')))
				monthly_display = float(Decimal(str(weekly_from_tot)) * Decimal('4.33'))
			except Exception:
				monthly_display = None

	# Prepare audit trail
	def format_actor_name(actor):
		if not actor:
			return 'System'
		full_name = ''
		get_full_name = getattr(actor, 'get_full_name', None)
		if callable(get_full_name):
			try:
				full_name = (get_full_name() or '').strip()
			except Exception:
				full_name = ''
		if not full_name:
			first_name = str(getattr(actor, 'first_name', '') or '').strip()
			last_name = str(getattr(actor, 'last_name', '') or '').strip()
			full_name = f"{first_name} {last_name}".strip()
		if full_name:
			return full_name
		return getattr(actor, 'username', None) or getattr(actor, 'email', None) or 'System'

	audit_trail = []
	approved_by_name = None
	disbursed_by_name = None
	for audit in audits_qs:
		action_lower = (audit.action or '').lower()
		actor_name = format_actor_name(getattr(audit, 'performed_by', None))

		if approved_by_name is None and 'approv' in action_lower:
			approved_by_name = actor_name
		if disbursed_by_name is None and 'disburs' in action_lower:
			disbursed_by_name = actor_name

		audit_trail.append({
			'event_id': audit.pk,
			'event_type': audit.action,
			'event_date': audit.created_at.isoformat(),
			'performed_by': actor_name,
			'notes': audit.details,
			'rejection_reason': loan.rejection_reason if ('reject' in audit.action.lower() or 'cancel' in audit.action.lower()) else None,
		})

	# Fallback to assigned loan admin when explicit audit actor is unavailable.
	admin_name = format_actor_name(getattr(loan, 'admin', None)) if getattr(loan, 'admin', None) else 'Not assigned'
	if approved_by_name is None and loan.approved_at:
		approved_by_name = admin_name
	if disbursed_by_name is None and loan.disbursed_at:
		disbursed_by_name = admin_name

	if approved_by_name is None:
		approved_by_name = 'Not approved yet'
	if disbursed_by_name is None:
		disbursed_by_name = 'Not disbursed yet'

	loan_status = (loan.status or '').lower()
	if loan_status in ('cancelled', 'canceled', 'rejected', 'defaulted'):
		decision_reason = loan.rejection_reason or 'No reason provided.'
	elif loan_status == 'pending':
		decision_reason = 'Awaiting admin approval.'
	else:
		decision_reason = 'Approved and in progress.'

	# Build documents list for template (FileFields + webhook data attachments)
	documents = []
	has_collateral_field = False
	has_signed_form_field = False
	webhook_attachments_count = 0
	static_files_count = 0

	# Database-stored documents
	if getattr(loan, 'collateral_documents_data', None) and loan.collateral_documents_data:
		has_collateral_field = True
		# Create download URL for database-stored document
		url = reverse('loans:download_document', args=[loan.id, 'collateral_documents'])
		doc_name = getattr(loan, 'collateral_documents_name', 'Collateral Documents')
		doc_type = getattr(loan, 'collateral_documents_type', 'application/pdf')
		documents.append({
			'name': doc_name, 
			'url': url, 
			'mime': doc_type,
			'document_type': 'Collateral Documents',
			'icon_class': 'fas fa-file-shield'
		})
	
	if getattr(loan, 'signed_application_form_data', None) and loan.signed_application_form_data:
		has_signed_form_field = True
		# Create download URL for database-stored document
		url = reverse('loans:download_document', args=[loan.id, 'signed_application_form'])
		doc_name = getattr(loan, 'signed_application_form_name', 'Signed Application Form')
		doc_type = getattr(loan, 'signed_application_form_type', 'application/pdf')
		documents.append({
			'name': doc_name, 
			'url': url, 
			'mime': doc_type,
			'document_type': 'Application Form',
			'icon_class': 'fas fa-file-signature'
		})

	# Check payment_webhook_data for any file/url attachments (common structure: {'attachments': [{'url':..., 'name':...}]})
	try:
		webhook = getattr(loan, 'payment_webhook_data', None) or {}
		if isinstance(webhook, dict):
			attachments = webhook.get('attachments') or webhook.get('files') or []
			for att in attachments:
				if isinstance(att, dict) and att.get('url'):
					doc_name = att.get('name') or 'Webhook Attachment'
					doc_mime = att.get('mime') or 'application/octet-stream'
					documents.append({
						'name': doc_name, 
						'url': att.get('url'), 
						'mime': doc_mime,
						'document_type': 'Payment Attachment',
						'icon_class': 'fas fa-file-invoice'
					})
					webhook_attachments_count += 1
	except Exception:
		pass

	# As a final fallback, look for static files under project `static/documents` that include the loan id
	try:
		static_dir = os.path.join(settings.BASE_DIR, 'static', 'documents')
		if os.path.isdir(static_dir):
			prefix = f'loan_{loan.pk}'
			for fname in os.listdir(static_dir):
				if fname.startswith(prefix):
					documents.append({
						'name': fname, 
						'url': settings.STATIC_URL + 'documents/' + fname, 
						'mime': 'application/octet-stream',
						'document_type': 'Static Document',
						'icon_class': 'fas fa-file-alt'
					})
					static_files_count += 1
	except Exception:
		pass

	context = {
		'loan': loan,
		'schedules': schedules,
		'penalties': penalties_qs,
		'payments': payments,
		'audit_trail': audit_trail,
		'schedules_generated': schedules_generated,
		'documents': documents,
		'display_weekly_payment': weekly_display,
		'display_monthly_payment': monthly_display,
		'approved_by_name': approved_by_name,
		'disbursed_by_name': disbursed_by_name,
		'decision_reason': decision_reason,
		# Diagnostic flags to help explain "no documents" cases in the UI
		'doc_source_collateral_field': has_collateral_field,
		'doc_source_signed_form_field': has_signed_form_field,
		'doc_source_webhook_count': webhook_attachments_count,
		'doc_source_static_count': static_files_count,
		# Loan data for JavaScript charts
		'loan_data': {
			'id': loan.id,
			'amount': float(loan.amount),
			'total_amount_to_repay': float(getattr(loan, 'total_amount_to_repay', 0) or 0),
			'current_duration_weeks': getattr(loan, 'current_duration_weeks', 0) or 0,
			'original_duration_weeks': getattr(loan, 'original_duration_weeks', 0) or 0,
			'applied_at': loan.applied_at.isoformat() if loan.applied_at else None,
			'approved_at': loan.approved_at.isoformat() if loan.approved_at else None,
			'status': loan.status,
		}
	}

	# We intentionally do NOT pull user-level documents into loan view.
	# Loan-related documents are stored on the Loan model FileFields.
	context['doc_source_user_docs_count'] = 0

	# Template moved under systems_users to use the shared dashboard layout
	return render(request, 'systems_users/loan_details.html', context)


def apply_loan(request):
	"""Render the loan application page for users and handle form submission."""
	if not request.user.is_authenticated:
		return redirect('users:login')
	
	# Prevent admin access to user pages - redirect to admin dashboard
	if request.user.is_staff or request.user.is_superuser:
		return redirect('/system-admin/loans/')
	
	# Get branches for the form
	branches = Branch.objects.filter(is_active=True).values('id', 'branch_name')
	
	# Get maximum duration from InterestRateConfig
	from loans.models import InterestRateConfig
	max_duration = InterestRateConfig.objects.filter(is_active=True).aggregate(max_duration=Max('duration_weeks'))['max_duration'] or 52
	
	# Create duration options list with labels
	duration_options = []
	for week in range(1, max_duration + 1):
		label = f"{week} week{'s' if week != 1 else ''}"
		if week % 4 == 0:
			months = week // 4
			label += f" ({months} month{'s' if months != 1 else ''})"
		duration_options.append((week, label))
	
	if request.method == 'POST':
		# Handle form submission
		try:
			# Extract form data (matching React component field names)
			first_name = request.POST.get('firstName')
			last_name = request.POST.get('lastName')
			email = request.POST.get('email')
			phone = request.POST.get('phone')
			id_number = request.POST.get('idNumber')
			branch_id = request.POST.get('branch')
			loan_amount = float(request.POST.get('loanAmount', 0))
			duration_weeks = int(request.POST.get('duration', 1))
			loan_purpose = request.POST.get('loanPurpose')
			employment_status = request.POST.get('employmentStatus')
			monthly_income = float(request.POST.get('monthlyIncome', 0))
			
			# Terms acceptance
			terms_accepted = request.POST.get('termsAccepted') == 'on'
			privacy_accepted = request.POST.get('privacyAccepted') == 'on'
			data_consent = request.POST.get('dataConsent') == 'on'
			
			# Calculate loan details using the service
			calc_result = LoanCalculator.calculate(loan_amount, duration_weeks)
			
			if not calc_result['success']:
				messages.error(request, calc_result['error'])
				return render(request, 'systems_users/apply_loans/apply_loan.html', {'branches': branches, 'max_duration': max_duration, 'duration_options': duration_options})
			
			# Extract calculated values
			interest_rate = calc_result['interest_rate']
			weekly_payment = calc_result['weekly_payment']
			total_interest = calc_result['total_interest']
			total_repayment = calc_result['total_repayment']
			
			# Get branch if provided
			branch = None
			if branch_id:
				try:
					# `branches` values use the `id` key; lookup by PK
					branch = Branch.objects.get(id=int(branch_id))
				except Branch.DoesNotExist:
					pass
			
			# Create loan application
			loan = Loan.objects.create(
				user=request.user,
				branch=branch,
				amount=loan_amount,
				original_duration_weeks=duration_weeks,
				original_interest_rate=interest_rate,
				current_duration_weeks=duration_weeks,
				current_interest_rate=interest_rate,
				status='pending',
				application_id=f"APP-{timezone.now().strftime('%Y%m%d%H%M%S')}",
				first_name=first_name,
				last_name=last_name,
				email=email,
				phone=phone,
				id_number=id_number,
				loan_purpose=loan_purpose,
				employment_status=employment_status,
				monthly_income=monthly_income,
				weekly_payment=weekly_payment,
				total_interest=total_interest,
				total_amount_to_repay=total_repayment,
				terms_accepted=terms_accepted,
				privacy_accepted=privacy_accepted,
				data_consent=data_consent,
				base_repayment_amount=total_repayment,
				total_repayment_due=total_repayment,
				remaining_balance=total_repayment,
			)
			
			# Handle file uploads (save directly to database)
			# Expected upload field names from the front-end
			files_to_save = [
				('collateralDocuments', 'collateral_documents'),
				('signedApplicationForm', 'signed_application_form'),
			]
			for field_name, doc_type in files_to_save:
				uploaded_file = request.FILES.get(field_name)
				if uploaded_file:
					# Read file content and save to database fields
					try:
						file_content = uploaded_file.read()
						if doc_type == 'collateral_documents':
							loan.collateral_documents_data = file_content
							loan.collateral_documents_name = uploaded_file.name
							loan.collateral_documents_size = uploaded_file.size
							loan.collateral_documents_type = uploaded_file.content_type
						elif doc_type == 'signed_application_form':
							loan.signed_application_form_data = file_content
							loan.signed_application_form_name = uploaded_file.name
							loan.signed_application_form_size = uploaded_file.size
							loan.signed_application_form_type = uploaded_file.content_type
					except Exception:
						# Fall back to ignoring file save errors but continue
						pass
			# Ensure loan has saved file references
			loan.save()
			
			# Log the application
			log_activity(
				user=request.user,
				action='loan_applied',
				description=f'Loan application submitted for MWK {loan_amount}',
				ip=request.META.get('REMOTE_ADDR'),
			)
			
			# Send confirmation email to applicant
			try:
				send_loan_application_confirmation_email(loan, request, async_send=True)
			except Exception as e:
				# Log email failure but don't fail the application
				print(f"Failed to send confirmation email: {e}")
			
			# Send notification emails to branch administrators
			if branch:
				try:
					# Get all active administrators for this branch
					admin_profiles = AdminProfile.objects.filter(
						branch=branch,
						user__is_active=True
					).select_related('user')
					
					for admin_profile in admin_profiles:
						try:
							send_loan_application_admin_notification_email(
								loan, admin_profile.user, request, async_send=True
							)
						except Exception as e:
							# Log individual admin email failure but continue
							print(f"Failed to send admin notification email to {admin_profile.user.email}: {e}")
				except Exception as e:
					# Log general admin email failure
					print(f"Failed to send admin notification emails: {e}")
			
			# Show success page with receipt
			application_data = {
				'first_name': loan.first_name,
				'last_name': loan.last_name,
				'email': loan.email,
				'phone': loan.phone,
				'id_number': loan.id_number,
				'branch': branch.branch_name if branch else 'N/A',
				'amount': loan.amount,
				'duration_weeks': loan.original_duration_weeks,
				'loan_purpose': loan.loan_purpose,
				'monthly_income': loan.monthly_income,
			}
			calculation_data = {
				'interest_rate': loan.original_interest_rate,
				'weekly_payment': loan.weekly_payment,
				'total_interest': loan.total_interest,
				'total_amount': loan.total_amount_to_repay,
			}
			context = {
				'application_data': application_data,
				'calculation_data': calculation_data,
				'application_id': loan.application_id,
			}
			return render(request, 'systems_users/apply_loans/receipt.html', context)
			
		except Exception as e:
			messages.error(request, f'Error submitting application: {str(e)}')
			return render(request, 'systems_users/apply_loans/apply_loan.html', {'branches': branches, 'max_duration': max_duration, 'duration_options': duration_options})
			
	return render(request, 'systems_users/apply_loans/apply_loan.html', {'branches': branches, 'max_duration': max_duration, 'duration_options': duration_options})


def loan_calculator(request):
	"""Render the loan calculator page."""
	if not request.user.is_authenticated:
		return redirect('users:login')
	
	# Prevent admin access to user pages - redirect to admin dashboard
	if request.user.is_staff or request.user.is_superuser:
		return redirect('/system-admin/loans/')
	
	# Get maximum duration from InterestRateConfig
	from loans.models import InterestRateConfig
	max_duration = InterestRateConfig.objects.filter(is_active=True).aggregate(max_duration=Max('duration_weeks'))['max_duration'] or 52
	
	# Create duration options list with labels
	duration_options = []
	for week in range(1, max_duration + 1):
		label = f"{week} week{'s' if week != 1 else ''}"
		if week % 4 == 0:
			months = week // 4
			label += f" ({months} month{'s' if months != 1 else ''})"
		duration_options.append((week, label))
	
	return render(request, 'systems_users/apply_loans/loan_calculator.html', {'duration_options': duration_options})


def api_get_durations(request):
	"""
	API endpoint to get available loan durations for a given amount.

	Returns the durations that have configured rates for the category matching the amount.
	"""
	try:
		if request.method != 'GET':
			return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

		amount_str = request.GET.get('amount')
		if not amount_str:
			return JsonResponse({'success': False, 'error': 'Amount parameter required'}, status=400)

		try:
			amount = float(amount_str)
		except ValueError:
			return JsonResponse({'success': False, 'error': 'Invalid amount value'}, status=400)

		from decimal import Decimal
		from loans.models import InterestRateConfig
		from django.utils import timezone
		from django.core.cache import cache

		category = InterestRateConfig.get_category_for_amount(Decimal(str(amount)))
		if not category:
			return JsonResponse({'success': False, 'error': 'No category found for this amount'}, status=400)

		# Create cache key based on category and current date
		as_of_date = timezone.now().date()
		cache_key = f'durations_{category.id}_{as_of_date.isoformat()}'

		# Try to get from cache first
		cached_durations = cache.get(cache_key)
		if cached_durations is not None:
			return JsonResponse({'success': True, 'durations': cached_durations})

		# If not in cache, query database
		durations = InterestRateConfig.objects.filter(
			category=category,
			effective_from__lte=as_of_date,
			is_active=True
		).filter(
			Q(effective_to__isnull=True) | Q(effective_to__gte=as_of_date)
		).values_list('duration_weeks', flat=True).distinct().order_by('duration_weeks')

		duration_options = []
		for dur in durations:
			label = f"{dur} Week{'s' if dur != 1 else ''}"
			duration_options.append({'value': dur, 'label': label})

		# Cache the result for 1 hour (3600 seconds)
		cache.set(cache_key, duration_options, 3600)

		return JsonResponse({'success': True, 'durations': duration_options})
	except Exception as e:
		return JsonResponse({'success': False, 'error': f'Internal error: {str(e)}'}, status=500)


def api_calculate_loan(request):
	"""
	API endpoint to calculate loan details based on configured rates.
	
	Example usage:
		from loans.services.loan_calculator import LoanCalculator
		result = LoanCalculator.calculate(amount=50000, duration_weeks=2)
		# Returns: {
		#     "success": True,
		#     "category_name": "Below 100K",
		#     "interest_rate": 30.0,
		#     "principal_amount": 50000.0,
		#     "total_interest": 15000.0,
		#     "total_repayment": 65000.0,
		#     "weekly_payment": 32500.0
		# }
	"""
	# Allow anonymous access for calculator (no authentication required)
	if request.method != 'POST':
		return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

	try:
		data = json.loads(request.body)
	except Exception:
		return JsonResponse({'success': False, 'error': 'Invalid JSON payload'}, status=400)

	amount = data.get('amount')
	duration_weeks = data.get('duration_weeks')

	# Basic input validation
	try:
		# Allow numeric strings as well
		amount_val = float(amount)
		duration_val = int(duration_weeks)
	except Exception:
		return JsonResponse({'success': False, 'error': 'Invalid amount or duration values'}, status=400)

	try:
		from loans.services.loan_calculator import LoanCalculator
		result = LoanCalculator.calculate(amount_val, duration_val)

		if result.get('success'):
			return JsonResponse(result)
		else:
			# Return 400 with error details from calculator service
			return JsonResponse({'success': False, 'error': result.get('error', 'Calculation failed')}, status=400)

	except Exception as e:
		return JsonResponse({'success': False, 'error': f'Internal error: {str(e)}'}, status=500)



def my_loans(request):
	"""Render the user's loans dashboard with real database data."""
	if not request.user.is_authenticated:
		if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
			return JsonResponse({'error': 'Authentication required'}, status=401)
		return redirect('users:login')
	
	# Prevent admin access to user pages
	if request.user.is_staff or request.user.is_superuser:
		return redirect('/system-admin/loans/')
	
	user = request.user
	
	# Get base queryset without prefetch - query payment data fresh from DB
	# Prefetch caches schedules/penalties even after refresh_from_db()
	base_loans = Loan.objects.filter(user=user).select_related('branch')
	
	# Apply search filter
	search_query = request.GET.get('search', '').strip()
	if search_query:
		base_loans = base_loans.filter(
			Q(id__icontains=search_query) |
			Q(branch__branch_name__icontains=search_query) |
			Q(status__icontains=search_query) |
			Q(amount__icontains=search_query)
		)
	
	# Apply status filter
	status_filter = request.GET.get('status', 'all')
	if status_filter != 'all':
		base_loans = base_loans.filter(status=status_filter)
	
	# Apply sorting
	sort_by = request.GET.get('sort', '-applied_at')
	sort_order = request.GET.get('order', 'desc')
	
	# Map sort fields to actual model fields
	sort_field_map = {
		'loan_id': 'id',
		'amount': 'amount',
		'status': 'status',
		'branch': 'branch__branch_name',
		'next_payment': 'next_payment_date',
		'progress': 'amount_paid',  # Sort by amount paid as proxy for progress
	}
	
	actual_sort_field = sort_field_map.get(sort_by, 'applied_at')
	if sort_order == 'desc':
		actual_sort_field = f'-{actual_sort_field}'
	
	# Apply sorting with status ordering (paid loans last)
	from django.db.models import Case, When, Value, IntegerField
	loans = base_loans.annotate(
		status_order=Case(
			When(status='paid', then=Value(0)),  # Paid loans get lowest priority (come last)
			default=Value(1),  # Other loans get higher priority (come first)
			output_field=IntegerField(),
		)
	).order_by('-status_order', actual_sort_field)
	
	# Pagination
	page_number = request.GET.get('page', 1)
	paginator = Paginator(loans, 10)  # Show 10 loans per page
	page_obj = paginator.get_page(page_number)
	
	# Build loans data from paginated results - include fresh payment data
	loans_data = []
	for loan in page_obj:
		# Get amount_paid and remaining_balance values from database query
		amount_paid = loan.amount_paid or Decimal('0')
		remaining_balance = loan.remaining_balance or Decimal('0')
		total_repayment = loan.total_repayment_due or Decimal('0')
		
		# Calculate progress based on fresh balance data
		total_due = float(amount_paid) + float(remaining_balance)
		if total_due > 0:
			progress = min(100, int((float(amount_paid) / total_due) * 100))
		else:
			progress = 0
		
		loan_data = {
			"loan_id": loan.id,
			"amount": float(loan.amount),
			"interest_rate": float(loan.current_interest_rate),
			"duration_weeks": loan.current_duration_weeks,
			"status": loan.status,
			"applied_at": loan.applied_at.isoformat() if loan.applied_at else None,
			"branch": loan.branch.branch_name if loan.branch else "Unknown",
			"total_paid": float(amount_paid),
			"remaining_balance": float(remaining_balance),
			"monthly_payment": float(total_repayment),
			"next_payment_date": loan.due_date.isoformat() if loan.due_date else None,
			"progress": progress,
		}
		loans_data.append(loan_data)
	
	# Check if this is an AJAX request for partial data
	is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
	
	if is_ajax:
		# For AJAX, only calculate basic stats needed for filtering using single query
		status_counts = loans.aggregate(
			total_loans=Count('id'),
			active_loans=Count('id', filter=Q(status='active')),
			pending_loans=Count('id', filter=Q(status='pending')),
			completed_loans=Count('id', filter=Q(status__in=['paid', 'cancelled'])),
			overdue_loans=Count('id', filter=Q(status='overdue'))
		)
		
		try:
			return JsonResponse({
				'loans': loans_data,
				'pagination': {
					'is_paginated': page_obj.has_other_pages(),
					'page_number': page_obj.number,
					'num_pages': paginator.num_pages,
					'has_previous': page_obj.has_previous(),
					'has_next': page_obj.has_next(),
					'previous_page_number': page_obj.previous_page_number() if page_obj.has_previous() else None,
					'next_page_number': page_obj.next_page_number() if page_obj.has_next() else None,
					'page_range': list(paginator.page_range),
				},
				'statistics': {
					'summary': status_counts
				}
			})
		except Exception as e:
			return JsonResponse({'error': f'Internal server error: {str(e)}'}, status=500)
	
	# Calculate statistics using full queryset (not paginated) - optimized with single queries
	status_counts = loans.aggregate(
		total_loans=Count('id'),
		active_loans=Count('id', filter=Q(status='active')),
		pending_loans=Count('id', filter=Q(status='pending')),
		completed_loans=Count('id', filter=Q(status__in=['paid', 'cancelled'])),
		overdue_loans=Count('id', filter=Q(status='overdue')),
		total_borrowed=Sum('amount'),
		total_paid=Sum('amount_paid'),
		total_outstanding=Sum('remaining_balance'),
		total_penalties=Sum('total_penalties'),
		avg_interest_rate=Avg('current_interest_rate'),
		avg_credit_score=Avg('credit_score')
	)
	
	total_loans = status_counts['total_loans'] or 0
	active_loans = status_counts['active_loans'] or 0
	pending_loans = status_counts['pending_loans'] or 0
	completed_loans = status_counts['completed_loans'] or 0
	overdue_loans = status_counts['overdue_loans'] or 0
	total_borrowed = status_counts['total_borrowed'] or 0
	total_paid = status_counts['total_paid'] or 0
	total_outstanding = status_counts['total_outstanding'] or 0
	total_penalties = status_counts['total_penalties'] or 0
	avg_interest_rate = status_counts['avg_interest_rate'] or 0
	avg_credit_score = status_counts['avg_credit_score'] or 0
	
	# Calculate current credit score based on paginated loans only
	base_score = 300  # Starting credit score
	current_credit_score = base_score
	if len(page_obj) > 0:
		last_loan = page_obj[0]  # Most recent from page
		if last_loan.amount_paid and last_loan.amount:
			repayment_ratio = last_loan.amount_paid / last_loan.amount
			current_credit_score += int(repayment_ratio * 200)
		current_credit_score += (len(page_obj) - 1) * 50
		current_credit_score = min(max(current_credit_score, 300), 850)
	
	# Monthly trends - Calculate from Payment model for past 6 months
	six_months_ago = timezone.now() - timedelta(days=180)
	monthly_trends_data = Payment.objects.filter(
		loan__user=user,
		status='completed',
		payment_date__gte=six_months_ago
	).annotate(
		month_trunc=TruncMonth('payment_date')
	).values('month_trunc').annotate(
		total_amount=Sum('amount')
	).order_by('month_trunc')
	
	# Format monthly trends for chart
	monthly_trends = []
	for item in monthly_trends_data:
		if item['month_trunc']:
			month_label = item['month_trunc'].strftime('%b %Y')  # e.g., "Nov 2025"
			monthly_trends.append({
				'month': month_label,
				'amount': float(item['total_amount'] or 0)
			})
	
	# Loan performance data (only for paginated loans shown on this page)
	# Use cached values from pagination without refresh
	loan_performance = []
	for loan in page_obj:
		# Using prefetch_related values - no refresh needed
		amount_paid = float(loan.amount_paid or 0)
		remaining = float(loan.remaining_balance or 0)
		total = amount_paid + remaining
		progress = min(100, int((amount_paid / total * 100))) if total > 0 else 0
		
		loan_performance.append({
			"loan": f"Loan #{loan.id}",
			"branch": loan.branch.branch_name if loan.branch else "Unknown",
			"status": loan.status,
			"progress": progress,
			"remaining": remaining,
			"paid": amount_paid,
			"amount": float(loan.total_repayment_due or 0)
		})
	
	# Branch distribution (only for paginated loans)
	branch_stats = {}
	for loan in page_obj:
		# Loan should still be fresh from previous refresh
		branch_name = loan.branch.branch_name if loan.branch else "Unknown"
		if branch_name not in branch_stats:
			branch_stats[branch_name] = {"count": 0, "amount": 0, "paid": 0}
		branch_stats[branch_name]["count"] += 1
		branch_stats[branch_name]["amount"] += float(loan.amount or 0)
		branch_stats[branch_name]["paid"] += float(loan.amount_paid or 0)
	
	branch_distribution = [
		{
			"branch": branch,
			"count": stats["count"],
			"amount": float(stats["amount"]),
			"paid": float(stats["paid"])
		} for branch, stats in branch_stats.items()
	]
	
	# Payment history - recent payments from paginated loans only
	# Query schedules fresh from database to get latest payment states
	payment_history_data = []
	for loan in page_obj:
		# Query latest paid schedules for this loan fresh from database
		paid_schedules = LoanSchedule.objects.filter(loan=loan, paid=True).order_by('-paid_at')[:3]
		for schedule in paid_schedules:
			payment_history_data.append({
				"schedule_id": schedule.id,
				"loan_id": schedule.loan.id,
				"branch": schedule.loan.branch.branch_name if schedule.loan.branch else "Unknown",
				"due_date": schedule.due_date.isoformat() if schedule.due_date else None,
				"paid_at": schedule.paid_at.isoformat() if schedule.paid_at else None,
				"principal_due": float(schedule.principal_due),
				"interest_due": float(schedule.interest_due),
				"total_due": float(schedule.total_due),
				"paid": True,
				"loan_status": schedule.loan.status
			})
	payment_history_data = payment_history_data[:10]
	
	# Upcoming payments - from paginated loans only
	today = timezone.now().date()
	upcoming_payments = []
	for loan in page_obj:
		# Query unpaid future schedules for this loan fresh from database
		unpaid_schedules = LoanSchedule.objects.filter(loan=loan, paid=False, due_date__gte=today).order_by('due_date')[:2]
		for schedule in unpaid_schedules:
			days_until_due = (schedule.due_date - today).days
			upcoming_payments.append({
				"schedule_id": schedule.id,
				"loan_id": schedule.loan.id,
				"branch": schedule.loan.branch.branch_name if schedule.loan.branch else "Unknown",
				"loan_status": schedule.loan.status,
				"due_date": schedule.due_date.isoformat() if schedule.due_date else None,
				"principal_due": float(schedule.principal_due),
				"interest_due": float(schedule.interest_due),
				"total_due": float(schedule.total_due),
				"days_until_due": days_until_due,
				"is_overdue": days_until_due < 0
			})
	
	# Build user data
	user_data = {
		"user": {
			"user_id": str(user.id),
			"first_name": getattr(user, 'first_name', ''),
			"last_name": getattr(user, 'last_name', ''),
			"email": getattr(user, 'email', ''),
			"phone": getattr(user, 'phone', ''),
			"id_number": getattr(user, 'id_number', ''),
			"address": getattr(user, 'address', ''),
			"date_of_birth": user.date_of_birth.isoformat() if getattr(user, 'date_of_birth', None) else None,
			"employment_status": getattr(user, 'employment_status', ''),
			"monthly_income": getattr(user, 'monthly_income', 0),
			"created_at": user.created_at.isoformat() if getattr(user, 'created_at', None) else None,
			"updated_at": user.updated_at.isoformat() if getattr(user, 'updated_at', None) else None
		},
		"loans": loans_data,
		"statistics": {
			"summary": {
				"total_applied_loans": total_loans,
				"total_applied_loan_amount": float(total_borrowed),
				"total_loans": total_loans,
				"active_loans": active_loans,
				"pending_loans": pending_loans,
				"completed_loans": completed_loans,
				"overdue_loans": overdue_loans,
				"total_borrowed": float(total_borrowed),
				"total_paid": float(total_paid),
				"total_outstanding": float(total_outstanding),
				"total_penalties": float(total_penalties),
				"avg_interest_rate": float(avg_interest_rate),
				"credit_score": current_credit_score
			},
			"charts": {
				"monthly_trends": monthly_trends,
				"loan_performance": loan_performance,
				"branch_distribution": branch_distribution
			},
			"metrics": {
				"payment_completion_rate": (total_paid / total_borrowed * 100) if total_borrowed > 0 else 0,
				"average_loan_amount": float(total_borrowed / total_loans) if total_loans > 0 else 0,
				"total_interest_paid": float(loans.aggregate(total=Sum('total_interest'))['total'] or 0),
				"active_loan_percentage": (active_loans / total_loans * 100) if total_loans > 0 else 0
			}
		},
		"payment_history": payment_history_data,
		"upcoming_payments": upcoming_payments,
		"pagination": {
			"is_paginated": page_obj.has_other_pages(),
			"page_number": page_obj.number,
			"num_pages": paginator.num_pages,
			"has_previous": page_obj.has_previous(),
			"has_next": page_obj.has_next(),
			"previous_page_number": page_obj.previous_page_number() if page_obj.has_previous() else None,
			"next_page_number": page_obj.next_page_number() if page_obj.has_next() else None,
			"page_range": list(paginator.page_range),
		}
	}
	
	# Check if this is an AJAX request for partial data
	if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
		try:
			# Return only loans data and pagination for AJAX requests
			return JsonResponse({
				'loans': loans_data,
				'pagination': {
					'is_paginated': page_obj.has_other_pages(),
					'page_number': page_obj.number,
					'num_pages': paginator.num_pages,
					'has_previous': page_obj.has_previous(),
					'has_next': page_obj.has_next(),
					'previous_page_number': page_obj.previous_page_number() if page_obj.has_previous() else None,
					'next_page_number': page_obj.next_page_number() if page_obj.has_next() else None,
					'page_range': list(paginator.page_range),
				},
				'statistics': {
					'summary': {
						'total_loans': total_loans,
						'active_loans': active_loans,
						'pending_loans': pending_loans,
						'completed_loans': completed_loans,
						'overdue_loans': overdue_loans,
					}
				}
			})
		except Exception as e:
			return JsonResponse({'error': f'Internal server error: {str(e)}'}, status=500)
	
	return render(request, 'systems_users/my_loans.html', {'user_data': user_data})


def delete_pending_loan(request, loan_id):
	"""Delete a pending loan application.

	Only allows deletion of loans with 'pending' status by the loan owner.
	"""
	if not request.user.is_authenticated:
		return JsonResponse({'success': False, 'error': 'Authentication required'}, status=401)

	if request.method != 'POST':
		return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

	try:
		loan = get_object_or_404(Loan, pk=loan_id, user=request.user)

		# Only allow deletion of pending loans
		if loan.status != 'pending':
			return JsonResponse({
				'success': False,
				'error': f'Cannot delete loan with status: {loan.status}. Only pending loans can be deleted.'
			}, status=400)

		# Log the deletion
		log_activity(
			user=request.user,
			action='loan_deleted',
			description=f'Pending loan application #{loan.application_id} deleted',
			ip=request.META.get('REMOTE_ADDR'),
		)

		# Clear database-stored documents
		try:
			if getattr(loan, 'collateral_documents_data', None):
				loan.collateral_documents_data = None
				loan.collateral_documents_name = None
				loan.collateral_documents_size = None
				loan.collateral_documents_type = None
		except Exception:
			pass
		try:
			if getattr(loan, 'signed_application_form_data', None):
				loan.signed_application_form_data = None
				loan.signed_application_form_name = None
				loan.signed_application_form_size = None
				loan.signed_application_form_type = None
		except Exception:
			pass

		# Delete the loan
		loan.delete()

		return JsonResponse({
			'success': True,
			'message': 'Loan application deleted successfully'
		})

	except Loan.DoesNotExist:
		return JsonResponse({'success': False, 'error': 'Loan not found'}, status=404)
	except Exception as e:
		return JsonResponse({
			'success': False,
			'error': f'An error occurred while deleting the loan: {str(e)}'
		}, status=500)


def download_document(request, loan_id, document_type):
	"""Download a document stored in the database for a specific loan."""
	from django.http import HttpResponse
	
	# Get the loan
	loan = get_object_or_404(Loan, pk=loan_id)
	
	# Permission check: only the owner or staff/admin can download
	user = getattr(request, 'user', None)
	if not user or not user.is_authenticated:
		return HttpResponseForbidden('Authentication required')
	
	if not (loan.user == user or user.is_staff or user.is_superuser):
		return HttpResponseForbidden('Permission denied')
	
	# Get document data based on type
	if document_type == 'collateral_documents':
		file_data = getattr(loan, 'collateral_documents_data', None)
		file_name = getattr(loan, 'collateral_documents_name', 'collateral_document.pdf')
		file_type = getattr(loan, 'collateral_documents_type', 'application/pdf')
	elif document_type == 'signed_application_form':
		file_data = getattr(loan, 'signed_application_form_data', None)
		file_name = getattr(loan, 'signed_application_form_name', 'signed_application.pdf')
		file_type = getattr(loan, 'signed_application_form_type', 'application/pdf')
	else:
		return HttpResponseForbidden('Invalid document type')
	
	# Check if document exists
	if not file_data:
		return HttpResponseForbidden('Document not found')
	
	# Create response with file data.
	# Use inline disposition so previews can render in-browser when supported.
	response = HttpResponse(file_data, content_type=file_type)
	response['Content-Disposition'] = f'inline; filename="{file_name}"'
	
	return response


# =============================================================================
# Admin API Endpoints for Loan Management
# =============================================================================

@login_required
def api_admin_loans(request):
	"""
	API endpoint to get loans for admin users with pagination, filtering, and search.
	
	Query parameters:
	- page: Page number (default: 1)
	- page_size: Items per page (default: 25, max: 100)
	- status: Filter by status (pending, approved, active, overdue, paid, cancelled, defaulted)
	- search: Search in name, email, phone, application_id
	- branch_id: Filter by branch ID
	- date_from: Filter applications from date (YYYY-MM-DD)
	- date_to: Filter applications to date (YYYY-MM-DD)
	- amount_min: Minimum loan amount
	- amount_max: Maximum loan amount
	- sort_by: Sort field (applied_at, amount, status, first_name, email)
	- sort_order: Sort order (asc, desc) - default desc
	"""
	user = request.user
	
	# Check if user is an admin
	try:
		admin_profile = user.admin_profile
	except AdminProfile.DoesNotExist:
		return JsonResponse({'error': 'Access denied. Admin profile required.'}, status=403)
	
	# Parse query parameters with defaults
	page = max(1, int(request.GET.get('page', 1)))
	page_size = min(100, max(10, int(request.GET.get('page_size', 25))))
	status_filter = request.GET.get('status', '').strip()
	search_query = request.GET.get('search', '').strip()
	branch_id = request.GET.get('branch_id', '').strip()
	date_from = request.GET.get('date_from', '').strip()
	date_to = request.GET.get('date_to', '').strip()
	amount_min = request.GET.get('amount_min', '').strip()
	amount_max = request.GET.get('amount_max', '').strip()
	sort_by = request.GET.get('sort_by', 'applied_at')
	sort_order = request.GET.get('sort_order', 'desc').lower()
	
	# Validate sort parameters
	valid_sort_fields = {
		'applied_at': 'applied_at',
		'amount': 'amount',
		'status': 'status',
		'first_name': 'first_name',
		'last_name': 'last_name',
		'email': 'email',
		'phone': 'phone',
		'credit_score': 'credit_score'
	}
	
	if sort_by not in valid_sort_fields:
		sort_by = 'applied_at'
	
	sort_field = valid_sort_fields[sort_by]
	if sort_order not in ['asc', 'desc']:
		sort_order = 'desc'
	
	ordering = f'-{sort_field}' if sort_order == 'desc' else sort_field
	
	# Base queryset with select_related for performance
	loans_qs = Loan.objects.select_related('branch').only(
		'id', 'application_id', 'first_name', 'last_name', 'email', 'phone', 
		'amount', 'status', 'credit_score', 'loan_purpose', 'applied_at', 
		'approved_at', 'branch__branch_name', 'branch__id',
		'current_duration_weeks', 'current_interest_rate', 'weekly_payment',
		'total_amount_to_repay', 'amount_paid', 'remaining_balance'
	)
	
	# Filter by branch if admin is assigned to one (unless superuser)
	if admin_profile.branch and not user.is_superuser:
		loans_qs = loans_qs.filter(branch=admin_profile.branch)
	elif branch_id and branch_id.isdigit():
		# Allow filtering by specific branch for superusers
		loans_qs = loans_qs.filter(branch_id=int(branch_id))
	
	# Apply status filter
	if status_filter:
		loans_qs = loans_qs.filter(status=status_filter)
	
	# Apply date range filters
	if date_from:
		try:
			from datetime import datetime
			date_from_obj = datetime.strptime(date_from, '%Y-%m-%d').date()
			loans_qs = loans_qs.filter(applied_at__date__gte=date_from_obj)
		except ValueError:
			pass  # Invalid date format, ignore filter
	
	if date_to:
		try:
			from datetime import datetime
			date_to_obj = datetime.strptime(date_to, '%Y-%m-%d').date()
			loans_qs = loans_qs.filter(applied_at__date__lte=date_to_obj)
		except ValueError:
			pass  # Invalid date format, ignore filter
	
	# Apply amount filters
	if amount_min:
		try:
			loans_qs = loans_qs.filter(amount__gte=float(amount_min))
		except ValueError:
			pass
	
	if amount_max:
		try:
			loans_qs = loans_qs.filter(amount__lte=float(amount_max))
		except ValueError:
			pass
	
	# Apply search filter
	if search_query:
		loans_qs = loans_qs.filter(
			Q(first_name__icontains=search_query) |
			Q(last_name__icontains=search_query) |
			Q(email__icontains=search_query) |
			Q(phone__icontains=search_query) |
			Q(application_id__icontains=search_query) |
			Q(id__icontains=search_query)
		)
	
	# Apply ordering
	loans_qs = loans_qs.order_by(ordering)
	
	# Get total count before pagination
	total_count = loans_qs.count()
	
	# Apply pagination
	paginator = Paginator(loans_qs, page_size)
	try:
		loans_page = paginator.page(page)
	except (PageNotAnInteger, EmptyPage):
		loans_page = paginator.page(1)
		page = 1
	
	# Build response data
	loans_data = []
	for loan in loans_page:
		loans_data.append({
			'id': loan.id,
			'loan_id': loan.id,
			'application_id': loan.application_id or f'LOAN-{loan.id}',
			'first_name': loan.first_name or '',
			'last_name': loan.last_name or '',
			'email': loan.email or '',
			'phone': loan.phone or '',
			'amount': float(loan.amount),
			'status': loan.status,
			'credit_score': loan.credit_score or 0,
			'loan_purpose': loan.loan_purpose or '',
			'purpose': loan.loan_purpose or '',
			'applied_at': loan.applied_at.isoformat() if loan.applied_at else None,
			'approved_at': loan.approved_at.isoformat() if loan.approved_at else None,
			'branch_id': loan.branch.id if loan.branch else None,
			'branch_name': loan.branch.branch_name if loan.branch else 'Not Assigned',
			'loan_term': loan.current_duration_weeks,
			'interest_rate': float(loan.current_interest_rate) if loan.current_interest_rate else 0,
			'weekly_payment': float(loan.weekly_payment) if loan.weekly_payment else 0,
			'monthly_payment': float(loan.monthly_payment) if loan.monthly_payment else 0,
			'total_amount': float(loan.total_amount_to_repay) if loan.total_amount_to_repay else float(loan.amount),
			'total_repayment_due': float(loan.total_repayment_due) if loan.total_repayment_due else 0,
			'amount_paid': float(loan.amount_paid) if loan.amount_paid else 0,
			'remaining_balance': float(loan.remaining_balance) if loan.remaining_balance else 0,
		})
	
	# Calculate status counts for badges
	status_counts = {}
	if not status_filter:  # Only calculate if not already filtered
		base_qs = Loan.objects.all()
		if admin_profile.branch and not user.is_superuser:
			base_qs = base_qs.filter(branch=admin_profile.branch)
		
		status_counts = dict(base_qs.values('status').annotate(count=Count('id')).values_list('status', 'count'))
	
	# Pagination info
	pagination_info = {
		'current_page': loans_page.number,
		'total_pages': paginator.num_pages,
		'has_previous': loans_page.has_previous(),
		'has_next': loans_page.has_next(),
		'total_count': total_count,
		'page_size': page_size,
		'start_index': loans_page.start_index(),
		'end_index': loans_page.end_index(),
	}
	
	response_data = {
		'success': True,
		'loans': loans_data,
		'pagination': pagination_info,
		'status_counts': status_counts,
		'filters': {
			'status': status_filter,
			'search': search_query,
			'branch_id': branch_id,
			'date_from': date_from,
			'date_to': date_to,
			'amount_min': amount_min,
			'amount_max': amount_max,
			'sort_by': sort_by,
			'sort_order': sort_order,
		}
	}
	
	return JsonResponse(response_data)


@login_required
def api_admin_loan_details(request, loan_id):
	"""
	API endpoint to get detailed information for a specific loan.
	
	Returns comprehensive loan data including schedules, payments, documents, and audit trail.
	"""
	user = request.user
	
	# Check if user is an admin
	try:
		admin_profile = user.admin_profile
	except AdminProfile.DoesNotExist:
		return JsonResponse({'error': 'Access denied. Admin profile required.'}, status=403)
	
	# Get the loan with related data
	try:
		loan = Loan.objects.select_related(
			'user', 'branch', 'admin'
		).prefetch_related(
			'schedules', 'penalties', 'payments', 'audits'
		).get(pk=loan_id)
	except Loan.DoesNotExist:
		return JsonResponse({'error': 'Loan not found.'}, status=404)
	
	# Check if admin has permission (must be same branch or super_admin)
	if not user.is_superuser and admin_profile.branch and loan.branch and loan.branch != admin_profile.branch:
		return JsonResponse({'error': 'You do not have permission to view this loan.'}, status=403)
	
	# Build comprehensive loan data
	loan_data = {
		'id': loan.id,
		'loan_id': loan.id,
		'application_id': loan.application_id or f'LOAN-{loan.id}',
		
		# Personal information
		'first_name': loan.first_name or (loan.user.first_name if loan.user else ''),
		'last_name': loan.last_name or (loan.user.last_name if loan.user else ''),
		'email': loan.email or (loan.user.email if loan.user else ''),
		'phone': loan.phone or (loan.user.phone if hasattr(loan.user, 'phone') and loan.user else ''),
		'id_number': loan.id_number or (loan.user.id_number if hasattr(loan.user, 'id_number') and loan.user else ''),
		'address': getattr(loan, 'address', '') or (loan.user.address if hasattr(loan.user, 'address') and loan.user else ''),
		
		# Loan details
		'amount': float(loan.amount),
		'status': loan.status,
		'loan_purpose': loan.loan_purpose or '',
		'employment_status': getattr(loan, 'employment_status', ''),
		'monthly_income': float(loan.monthly_income) if loan.monthly_income else 0,
		'credit_score': loan.credit_score or 0,
		
		# Financial details
		'original_duration_weeks': loan.original_duration_weeks or 0,
		'current_duration_weeks': loan.current_duration_weeks or 0,
		'current_interest_rate': float(loan.current_interest_rate) if loan.current_interest_rate else 0,
		'weekly_payment': float(loan.weekly_payment) if loan.weekly_payment else 0,
		'monthly_payment': float(loan.monthly_payment) if loan.monthly_payment else 0,
		'total_interest': float(loan.total_interest) if loan.total_interest else 0,
		'total_amount_to_repay': float(loan.total_amount_to_repay) if loan.total_amount_to_repay else float(loan.amount),
		'amount_paid': float(loan.amount_paid) if loan.amount_paid else 0,
		'remaining_balance': float(loan.remaining_balance) if loan.remaining_balance else 0,
		'total_penalties': float(sum(p.penalty_amount for p in loan.penalties.all())),
		
		# Dates
		'applied_at': loan.applied_at.isoformat() if loan.applied_at else None,
		'approved_at': loan.approved_at.isoformat() if loan.approved_at else None,
		'disbursed_at': getattr(loan, 'disbursed_at', None) and loan.disbursed_at.isoformat(),
		'due_date': getattr(loan, 'due_date', None) and loan.due_date.isoformat(),
		
		# Branch and admin info
		'branch_id': loan.branch.id if loan.branch else None,
		'branch_name': loan.branch.branch_name if loan.branch else 'Not Assigned',
		'admin_id': loan.admin.id if loan.admin else None,
		'admin_name': f"{loan.admin.first_name} {loan.admin.last_name}" if loan.admin else None,
		
		# Calculate additional fields
		'days_overdue': 0,  # Calculate based on current date and due dates
	}
	
	# Calculate days overdue
	from django.utils import timezone
	today = timezone.now().date()
	if loan.status in ['active', 'overdue']:
		overdue_schedules = loan.schedules.filter(paid=False, due_date__lt=today)
		if overdue_schedules.exists():
			oldest_overdue = overdue_schedules.order_by('due_date').first()
			loan_data['days_overdue'] = (today - oldest_overdue.due_date).days
	
	# Repayment schedules
	repayment_schedules = []
	for schedule in loan.schedules.all().order_by('due_date'):
		repayment_schedules.append({
			'id': schedule.id,
			'due_date': schedule.due_date.isoformat(),
			'principal_due': float(schedule.principal_due) if schedule.principal_due else 0,
			'interest_due': float(schedule.interest_due) if schedule.interest_due else 0,
			'penalties_due': float(getattr(schedule, 'penalties_due', 0) or 0),
			'total_due': float(schedule.total_due) if schedule.total_due else 0,
			'paid': schedule.paid,
			'paid_at': schedule.paid_at.isoformat() if schedule.paid_at else None,
			'payment_amount': float(schedule.payment_amount) if schedule.payment_amount else 0,
			'status': 'paid' if schedule.paid else ('overdue' if schedule.due_date < today else 'pending'),
		})
	
	loan_data['repayment_schedules'] = repayment_schedules
	
	# Payments
	payments = []
	for payment in loan.payments.all().order_by('-payment_date'):
		payments.append({
			'id': payment.id,
			'amount': float(payment.amount),
			'payment_date': payment.payment_date.isoformat(),
			'payment_method': payment.payment_method or 'N/A',
			'transaction_id': payment.transaction_id or 'N/A',
			'status': payment.status or 'completed',
			'notes': getattr(payment, 'notes', '') or '',
		})
	
	loan_data['payments'] = payments
	
	# Documents (check for database-stored documents)
	documents = []
	if getattr(loan, 'collateral_documents_data', None):
		documents.append({
			'name': loan.collateral_documents_name or 'Collateral Document',
			'type': 'collateral',
			'size': loan.collateral_documents_size,
			'mime_type': loan.collateral_documents_type,
			'download_url': reverse('loans:download_document', args=[loan.id, 'collateral_documents']),
		})
	
	if getattr(loan, 'signed_application_form_data', None):
		documents.append({
			'name': loan.signed_application_form_name or 'Signed Application Form',
			'type': 'application',
			'size': loan.signed_application_form_size,
			'mime_type': loan.signed_application_form_type,
			'download_url': reverse('loans:download_document', args=[loan.id, 'signed_application_form']),
		})
	
	loan_data['documents'] = documents
	
	# For base64 document data (if needed by frontend)
	if getattr(loan, 'collateral_documents_data', None):
		import base64
		loan_data['collateral_document'] = base64.b64encode(loan.collateral_documents_data).decode('utf-8')
	
	if getattr(loan, 'signed_application_form_data', None):
		import base64
		loan_data['signed_application_form'] = base64.b64encode(loan.signed_application_form_data).decode('utf-8')
	
	# Audit trail
	audit_trail = []
	for audit in loan.audits.all().order_by('-created_at'):
		audit_trail.append({
			'id': audit.id,
			'event_type': audit.action,
			'event_date': audit.created_at.isoformat(),
			'notes': audit.details or '',
			'performed_by': audit.performed_by.email if audit.performed_by else 'System',
			'rejection_reason': loan.rejection_reason if ('reject' in audit.action.lower() or 'cancel' in audit.action.lower()) else None,
		})
	
	loan_data['audit_trail'] = audit_trail
	
	return JsonResponse(loan_data)


@login_required
def api_admin_branches(request):
	"""API endpoint to get all active branches."""
	branches = Branch.objects.filter(is_active=True).values('id', 'branch_name', 'branch_code', 'location')
	return JsonResponse(list(branches), safe=False)


@login_required
@require_http_methods(["POST"])
def api_admin_loan_action(request, loan_id):
	"""
	API endpoint to approve or reject a loan.
	
	Expected POST body:
	{
		"action": "approve" or "reject",
		"reason": "optional reason for rejection"
	}
	"""
	user = request.user
	
	# Check if user is an admin
	try:
		admin_profile = user.admin_profile
	except AdminProfile.DoesNotExist:
		return JsonResponse({'success': False, 'error': 'Access denied. Admin profile required.'}, status=403)
	
	# Get the loan
	try:
		loan = Loan.objects.get(pk=loan_id)
	except Loan.DoesNotExist:
		return JsonResponse({'success': False, 'error': 'Loan not found.'}, status=404)
	
	# Check if admin has permission (must be same branch or super_admin)
	if not user.is_superuser and admin_profile.branch and loan.branch and loan.branch != admin_profile.branch:
		return JsonResponse({'success': False, 'error': 'You do not have permission to modify this loan.'}, status=403)
	
	# Parse request body. Support both JSON and form-encoded requests (some clients post form data).
	try:
		content_type = request.META.get('CONTENT_TYPE', '') or request.content_type or ''
	except Exception:
		content_type = ''

	# Optional activity logging (no-op in current implementation, but kept for compatibility)
	# `log_activity` is imported at module load with a safe fallback no-op.

	data = {}
	if content_type.startswith('application/json'):
		try:
			# request.body is bytes in Django; json.loads accepts bytes on py3.11+, decode to be safe
			payload = request.body.decode('utf-8') if isinstance(request.body, (bytes, bytearray)) else request.body
			data = json.loads(payload or '{}')
		except Exception:
			return JsonResponse({'success': False, 'error': 'Invalid JSON payload.'}, status=400)
	else:
		# Fallback to form-encoded POST data (e.g., from HTML forms or some JS libraries)
		try:
			data = request.POST.dict() if hasattr(request, 'POST') else {}
		except Exception:
			data = {}

	action = (data.get('action') or '').lower()
	reason = data.get('reason', '')
	
	if action not in ['approve', 'reject']:
		return JsonResponse({'success': False, 'error': 'Invalid action. Use "approve" or "reject".'}, status=400)
	
	# Only pending loans can be approved/rejected
	if loan.status != 'pending':
		return JsonResponse({'success': False, 'error': f'Cannot {action} loan with status: {loan.status}'}, status=400)
	
	# Perform the action inside a DB transaction and with defensive error handling
	from django.db import transaction
	try:
		with transaction.atomic():
			if action == 'approve':
				loan.status = 'approved'
				loan.approved_at = timezone.now()
				loan.admin = user
				# Set due date to the end of the loan term
				loan.due_date = loan.approved_at.date() + timezone.timedelta(weeks=loan.current_duration_weeks)
				loan.save()

				# Generate loan repayment schedule
				from loans.services.penalty_rescheduling_service import PenaltyReschedulingService
				schedule_generated = PenaltyReschedulingService.generate_loan_schedule(loan)
				if not schedule_generated:
					# Fail the approval if schedule generation fails
					raise Exception(f"Failed to generate repayment schedule for loan {loan.id}")

				# Create commission on approval
				from loans.services.commission_service import CommissionService
				try:
					commission = CommissionService.create_commission_on_approval(loan)
					if not commission:
						print(f"Warning: Failed to create commission for loan {loan.id}")
				except Exception as commission_error:
					# Log commission failure but don't fail the approval
					print(f"Warning: Error creating commission for loan {loan.id}: {commission_error}")

				# Log the action
				log_activity(
					user=user,
					action='loan_approved',
					description=f'Loan #{loan.application_id} approved',
					ip=request.META.get('REMOTE_ADDR'),
				)

				# Send approval email notification
				try:
					send_loan_approval_email(loan, request)
				except Exception as email_error:
					# Log email failure but don't fail the approval
					print(f"Warning: Failed to send approval email for loan {loan.application_id}: {email_error}")

				return JsonResponse({
					'success': True,
					'message': 'Loan approved successfully.',
					'new_status': 'approved'
				})

			elif action == 'reject':
				loan.status = 'cancelled'
				loan.rejection_reason = reason  # Store the rejection reason
				loan.rejected_at = timezone.now()
				loan.admin = user
				loan.save()

				# Get rejection reason text for email
				rejection_reason_text = reason
				try:
					if reason and reason.isdigit():
						rejection_reason_obj = LoanRejectionReason.objects.get(id=int(reason), is_active=True)
						# Format the message template with loan data
						template = rejection_reason_obj.message_template
						rejection_reason_text = template.format(
							loan_id=loan.application_id,
							user_name=f"{loan.first_name} {loan.last_name}",
							amount=loan.amount,
							duration_weeks=loan.original_duration_weeks,
							email=loan.email,
							phone=loan.phone or 'N/A',
							branch_name=loan.branch.branch_name if loan.branch else 'N/A'
						)
						MessagingService.send_loan_rejection_message(loan, rejection_reason_obj)
				except (LoanRejectionReason.DoesNotExist, ValueError, KeyError):
					# If formatting fails, use the template as-is or fall back to reason
					try:
						if reason and reason.isdigit():
							rejection_reason_obj = LoanRejectionReason.objects.get(id=int(reason), is_active=True)
							rejection_reason_text = rejection_reason_obj.message_template
					except:
						pass

				# Send rejection email notification
				try:
					send_loan_rejection_email(loan, rejection_reason_text, request)
				except Exception as email_error:
					# Log email failure but don't fail the rejection
					print(f"Warning: Failed to send rejection email for loan {loan.application_id}: {email_error}")

				# Log the action
				log_activity(
					user=user,
					action='loan_rejected',
					description=f'Loan #{loan.application_id} rejected. Reason: {reason}',
					ip=request.META.get('REMOTE_ADDR'),
				)

				return JsonResponse({
					'success': True,
					'message': 'Loan rejected successfully.',
					'new_status': 'cancelled'
				})
			else:
				return JsonResponse({'success': False, 'error': 'Unsupported action.'}, status=400)
	except Exception as e:
		# Defensive: log and return a clear 500 with the error message and, in DEBUG, the traceback
		try:
			log_activity(
				user=user,
				action='loan_action_failed',
				description=f'Failed to {action} loan #{getattr(loan, "application_id", loan.id)}: {str(e)}',
				ip=request.META.get('REMOTE_ADDR'),
			)
		except Exception:
			pass
		# Include traceback when running in DEBUG to help local debugging
		import traceback as _tb
		details = None
		try:
			from django.conf import settings as _settings
			if getattr(_settings, 'DEBUG', False):
				details = _tb.format_exc()
		except Exception:
			details = _tb.format_exc()

		resp = {'success': False, 'error': f'Internal error: {str(e)}'}
		if details:
			resp['details'] = details
		return JsonResponse(resp, status=500)

