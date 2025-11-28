from django.shortcuts import render, get_object_or_404, redirect
from django.http import HttpResponseForbidden, JsonResponse
from django.contrib import messages
from django.utils import timezone
from django.db.models import Max, Q, Sum, Avg, Count
from django.db.models.functions import TruncMonth
from .models import Loan, LoanSchedule
from loans.services.loan_calculator import LoanCalculator
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from django.conf import settings
from django.urls import reverse
from users.models import Branch
import os, json
from users.models import Branch, UserDocument
from logs.utils import log_activity  # Assuming log_activity is in logs.utils


def loan_details(request, loan_id):
	"""Display full details for a single loan.

	Access is allowed for the loan owner or staff users.
	"""
	loan = get_object_or_404(
		Loan.objects.select_related('user', 'branch').prefetch_related('schedules', 'penalties', 'payments', 'audits'),
		pk=loan_id,
	)

	# Permission: only the owner or staff/admin can view
	user = getattr(request, 'user', None)
	if not user or (not user.is_authenticated):
		return HttpResponseForbidden('Authentication required')

	if loan.user_id != user.id and not (hasattr(user, 'is_staff') and user.is_staff):
		return HttpResponseForbidden('You do not have permission to view this loan')

	# Prepare schedules: use saved schedules if present, otherwise generate a preview
	saved_schedules = list(loan.schedules.all())
	# Convert saved schedules (model instances) to JSON-serializable dicts
	def schedule_to_dict(sch):
		return {
			'due_date': sch.due_date.isoformat() if getattr(sch, 'due_date', None) else None,
			'principal_due': float(sch.principal_due) if getattr(sch, 'principal_due', None) is not None else 0.0,
			'interest_due': float(sch.interest_due) if getattr(sch, 'interest_due', None) is not None else 0.0,
			'penalties_due': float(sch.penalties_due) if getattr(sch, 'penalties_due', None) is not None else 0.0,
			'paid': bool(getattr(sch, 'paid', False)),
			'paid_at': sch.paid_at.isoformat() if getattr(sch, 'paid_at', None) else None,
			'payment_amount': float(sch.payment_amount) if getattr(sch, 'payment_amount', None) is not None else 0.0,
			'total_due': float(getattr(sch, 'principal_due', 0) or 0) + float(getattr(sch, 'interest_due', 0) or 0) + float(getattr(sch, 'penalties_due', 0) or 0),
		}

	schedules = [schedule_to_dict(s) for s in saved_schedules]
	schedules_generated = False
	if not saved_schedules:
		# Try to build an in-memory schedule preview using the loan calculator
		try:
			calc = LoanCalculator.calculate(loan.amount, loan.current_duration_weeks)
			if calc.get('success'):
				total_interest = calc.get('total_interest') or 0
				weekly_payment = calc.get('weekly_payment') or 0
				weeks = int(calc.get('used_duration_weeks') or loan.current_duration_weeks or 1)
				principal_per_week = float(loan.amount) / weeks if weeks else 0.0
				interest_per_week = float(total_interest) / weeks if weeks else 0.0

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
	for payment in loan.payments.all():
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
			# Ask calculator as a last resort
			try:
				calc = LoanCalculator.calculate(loan.amount, loan.current_duration_weeks or loan.original_duration_weeks)
				if calc.get('success'):
					weekly_display = float(calc.get('weekly_payment') or 0)
			except Exception:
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
	audit_trail = []
	for audit in loan.audits.all():
		audit_trail.append({
			'event_id': audit.pk,
			'event_type': audit.action,
			'event_date': audit.created_at.isoformat(),
			'notes': audit.details,
		})

	# Build documents list for template (FileFields + webhook data attachments)
	documents = []
	has_collateral_field = False
	has_signed_form_field = False
	webhook_attachments_count = 0
	static_files_count = 0

	# FileField entries
	if getattr(loan, 'collateral_documents', None):
		has_collateral_field = True
		try:
			url = loan.collateral_documents.url
			if url:
				documents.append({'name': 'Collateral Document', 'url': url, 'mime': 'application/pdf'})
		except Exception:
			# silently ignore storage access errors
			pass
	if getattr(loan, 'signed_application_form', None):
		has_signed_form_field = True
		try:
			url = loan.signed_application_form.url
			if url:
				documents.append({'name': 'Signed Application', 'url': url, 'mime': 'application/pdf'})
		except Exception:
			pass

	# Check payment_webhook_data for any file/url attachments (common structure: {'attachments': [{'url':..., 'name':...}]})
	try:
		webhook = getattr(loan, 'payment_webhook_data', None) or {}
		if isinstance(webhook, dict):
			attachments = webhook.get('attachments') or webhook.get('files') or []
			for att in attachments:
				if isinstance(att, dict) and att.get('url'):
					documents.append({'name': att.get('name') or 'Attachment', 'url': att.get('url'), 'mime': att.get('mime') or ''})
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
					documents.append({'name': fname, 'url': settings.STATIC_URL + 'documents/' + fname, 'mime': ''})
					static_files_count += 1
	except Exception:
		pass

	context = {
		'loan': loan,
		'schedules': schedules,
		'penalties': loan.penalties.all(),
		'payments': payments,
		'audit_trail': audit_trail,
		'schedules_generated': schedules_generated,
		'documents': documents,
		'display_weekly_payment': weekly_display,
		'display_monthly_payment': monthly_display,
		# Diagnostic flags to help explain "no documents" cases in the UI
		'doc_source_collateral_field': has_collateral_field,
		'doc_source_signed_form_field': has_signed_form_field,
		'doc_source_webhook_count': webhook_attachments_count,
		'doc_source_static_count': static_files_count,
	}

	# Include user documents (UserDocument stored in DB) if available and accessible to this user
	# Filter user documents to those that reference this loan via metadata or filename heuristics
	try:
		user_docs = []
		if loan.user:
			for ud in getattr(loan.user, 'documents').filter(is_active=True):
				include_doc = False
				# Check metadata for explicit loan reference (common keys)
				try:
					meta = ud.metadata or {}
				except Exception:
					meta = {}
				if isinstance(meta, dict):
					# common metadata keys that might point to a loan
					for key in ('loan_id', 'loan_pk', 'application_id', 'application', 'loan'):
						val = meta.get(key)
						if val is not None:
							# compare both string and numeric forms
							if str(val) == str(loan.pk):
								include_doc = True
								break
				# Filename or document name heuristics (fallback)
				if not include_doc:
					fn = (ud.file_name or '')
					dn = (ud.document_name or '')
					if fn and str(loan.pk) in fn:
						include_doc = True
					elif dn and str(loan.pk) in dn:
						include_doc = True
				# Only include the doc if it appears tied to this loan
				if not include_doc:
					continue
				# build preview URL (users:preview_document) which serves inline bytes
				try:
					url = reverse('users:preview_document', args=[str(ud.id)])
				except Exception:
					url = None
				user_docs.append({
					'name': ud.document_name or ud.document_type,
					'url': url,
					'mime': ud.content_type,
					'status': ud.status,
					'uploaded_at': ud.uploaded_at,
				})
		# Merge user_docs (loan-specific) before other documents
		documents = user_docs + documents
		# update context with merged list and counts
		context['documents'] = documents
		context['doc_source_user_docs_count'] = len(user_docs)
	except Exception:
		# keep existing documents list on error
		context['doc_source_user_docs_count'] = 0

	# Template moved under systems_users to use the shared dashboard layout
	return render(request, 'systems_users/loan_details.html', context)


def apply_loan(request):
	"""Render the loan application page for users and handle form submission."""
	if not request.user.is_authenticated:
		return redirect('users:login')
	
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
			
			# Handle file uploads (matching React component)
			files_to_save = [
				('qualleturalDocuments', 'qualletural'),
				('signedApplicationForm', 'signed_application'),
			]
			
			for field_name, doc_type in files_to_save:
				uploaded_file = request.FILES.get(field_name)
				if uploaded_file:
					# Read file content
					file_content = uploaded_file.read()
					# Attach loan reference in metadata so documents can be linked to this loan
					try:
						metadata = {'loan_id': str(loan.pk), 'application_id': loan.application_id}
					except Exception:
						metadata = {'loan_id': None, 'application_id': None}
					UserDocument.objects.create(
						user=request.user,
						document_type=doc_type,
						document_name=uploaded_file.name,
						file_data=file_content,
						file_name=uploaded_file.name,
						file_size=uploaded_file.size,
						content_type=uploaded_file.content_type,
						status='pending',
						metadata=metadata,
					)
			
			# Log the application
			log_activity(
				user=request.user,
				action='loan_applied',
				description=f'Loan application submitted for MWK {loan_amount}',
				ip=request.META.get('REMOTE_ADDR'),
			)
			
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

		category = InterestRateConfig.get_category_for_amount(Decimal(str(amount)))
		if not category:
			return JsonResponse({'success': False, 'error': 'No category found for this amount'}, status=400)

		as_of_date = timezone.now().date()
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


def apply_loan(request):
	"""Render the loan application page for users and handle form submission."""
	if not request.user.is_authenticated:
		return redirect('users:login')
	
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
			
			# Handle file uploads (matching React component)
			files_to_save = [
				('qualleturalDocuments', 'qualletural'),
				('signedApplicationForm', 'signed_application'),
			]
			
			for field_name, doc_type in files_to_save:
				uploaded_file = request.FILES.get(field_name)
				if uploaded_file:
					# Read file content
					file_content = uploaded_file.read()
					# Attach loan reference in metadata so documents can be linked to this loan
					try:
						metadata = {'loan_id': str(loan.pk), 'application_id': loan.application_id}
					except Exception:
						metadata = {'loan_id': None, 'application_id': None}
					UserDocument.objects.create(
						user=request.user,
						document_type=doc_type,
						document_name=uploaded_file.name,
						file_data=file_content,
						file_name=uploaded_file.name,
						file_size=uploaded_file.size,
						content_type=uploaded_file.content_type,
						status='pending',
						metadata=metadata,
					)
			
			# Log the application
			log_activity(
				user=request.user,
				action='loan_applied',
				description=f'Loan application submitted for MWK {loan_amount}',
				ip=request.META.get('REMOTE_ADDR'),
			)
			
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
def my_loans(request):
	"""Render the user's loans dashboard with real database data."""
	if not request.user.is_authenticated:
		return redirect('users:login')
	
	user = request.user
	
	# Get user's loans with related data
	loans = Loan.objects.filter(user=user).select_related('branch').prefetch_related('schedules', 'penalties')
	
	# Build loans data
	loans_data = []
	for loan in loans:
		schedules = loan.schedules.all().order_by('due_date')
		penalties = loan.penalties.all()
		
		loan_data = {
			"loan_id": loan.id,
			"user_id": user.id,
			"branch": loan.branch.branch_name if loan.branch else None,
			"amount": float(loan.amount),
			"interest_rate": float(loan.current_interest_rate),
			"duration_weeks": loan.current_duration_weeks,
			"duration_months": loan.duration_months,
			"status": loan.status,
			"applied_at": loan.applied_at.isoformat(),
			"approved_at": loan.approved_at.isoformat() if loan.approved_at else None,
			"closed_at": loan.closed_at.isoformat() if loan.closed_at else None,
			"monthly_payment": float(loan.monthly_payment),
			"total_paid": float(loan.total_paid),
			"remaining_balance": float(loan.remaining_balance),
			"next_payment_date": loan.next_payment_date.isoformat() if loan.next_payment_date else None,
			"payments_made": loan.payments_made,
			"total_payments": loan.total_payments,
			"credit_score": loan.credit_score,
			"total_repayment_due": float(loan.total_repayment_due),
			"progress": int((loan.amount_paid / loan.total_repayment_due) * 100) if loan.total_repayment_due > 0 else 0,
			"schedules": [
				{
					"schedule_id": schedule.id,
					"due_date": schedule.due_date.isoformat(),
					"principal_due": float(schedule.principal_due),
					"interest_due": float(schedule.interest_due),
					"total_due": float(schedule.total_due),
					"paid": schedule.paid,
					"paid_at": schedule.paid_at.isoformat() if schedule.paid_at else None
				} for schedule in schedules
			],
			"penalties": [
				{
					"penalty_id": penalty.id,
					"penalty_date": penalty.penalty_date.isoformat(),
					"penalty_amount": float(penalty.penalty_amount),
					"reason": penalty.reason
				} for penalty in penalties
			],
			"audit_trail": [],  # TODO: Implement audit trail if needed
			"penalty_count": penalties.count(),
			"audit_count": 0  # TODO: Implement audit count if needed
		}
		loans_data.append(loan_data)
	
	# Calculate statistics
	total_loans = loans.count()
	active_loans = loans.filter(status='active').count()
	pending_loans = loans.filter(status='pending').count()
	completed_loans = loans.filter(status__in=['paid', 'cancelled']).count()
	overdue_loans = loans.filter(status='overdue').count()
	
	total_borrowed = loans.aggregate(total=Sum('amount'))['total'] or 0
	total_paid = loans.aggregate(total=Sum('amount_paid'))['total'] or 0
	total_outstanding = loans.aggregate(total=Sum('remaining_balance'))['total'] or 0
	
	avg_interest_rate = loans.aggregate(avg=Avg('current_interest_rate'))['avg'] or 0
	avg_credit_score = loans.aggregate(avg=Avg('credit_score'))['avg'] or 0
	
	# Monthly trends - payments by month
	from django.db.models.functions import TruncMonth
	monthly_payments = LoanSchedule.objects.filter(
		loan__user=user, 
		paid=True
	).annotate(
		month=TruncMonth('paid_at')
	).values('month').annotate(
		amount=Sum('payment_amount'),
		count=Count('id')
	).order_by('month')
	
	monthly_trends = [
		{
			"month": payment['month'].strftime('%b %Y'),
			"amount": float(payment['amount']),
			"count": payment['count']
		} for payment in monthly_payments
	]
	
	# Loan performance data
	loan_performance = [
		{
			"loan": f"Loan #{loan.id}",
			"branch": loan.branch.branch_name if loan.branch else "Unknown",
			"status": loan.status,
			"progress": int((loan.amount_paid / loan.total_repayment_due) * 100) if loan.total_repayment_due > 0 else 0,
			"remaining": float(loan.remaining_balance),
			"paid": float(loan.amount_paid),
			"amount": float(loan.total_repayment_due)
		} for loan in loans
	]
	
	# Branch distribution
	branch_stats = loans.values('branch__branch_name').annotate(
		count=Count('id'),
		amount=Sum('amount'),
		paid=Sum('amount_paid')
	).order_by('branch__branch_name')
	
	branch_distribution = [
		{
			"branch": stat['branch__branch_name'] or "Unknown",
			"count": stat['count'],
			"amount": float(stat['amount']),
			"paid": float(stat['paid'] or 0)
		} for stat in branch_stats
	]
	
	# Payment history - recent payments
	payment_history = LoanSchedule.objects.filter(
		loan__user=user, 
		paid=True
	).select_related('loan', 'loan__branch').order_by('-paid_at')[:10]
	
	payment_history_data = [
		{
			"schedule_id": payment.id,
			"loan_id": payment.loan.id,
			"branch": payment.loan.branch.branch_name if payment.loan.branch else "Unknown",
			"due_date": payment.due_date.isoformat(),
			"paid_at": payment.paid_at.isoformat(),
			"principal_due": float(payment.principal_due),
			"interest_due": float(payment.interest_due),
			"total_due": float(payment.total_due),
			"paid": True,
			"loan_status": payment.loan.status
		} for payment in payment_history
	]
	
	# Upcoming payments
	today = timezone.now().date()
	upcoming_schedules = LoanSchedule.objects.filter(
		loan__user=user,
		paid=False,
		due_date__gte=today
	).select_related('loan', 'loan__branch').order_by('due_date')[:5]
	
	upcoming_payments = []
	for schedule in upcoming_schedules:
		days_until_due = (schedule.due_date - today).days
		upcoming_payments.append({
			"schedule_id": schedule.id,
			"loan_id": schedule.loan.id,
			"branch": schedule.loan.branch.branch_name if schedule.loan.branch else "Unknown",
			"loan_status": schedule.loan.status,
			"due_date": schedule.due_date.isoformat(),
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
			"first_name": user.first_name,
			"last_name": user.last_name,
			"email": user.email,
			"phone": getattr(user, 'phone', ''),
			"id_number": getattr(user, 'id_number', ''),
			"address": getattr(user, 'address', ''),
			"date_of_birth": getattr(user, 'date_of_birth', None),
			"employment_status": getattr(user, 'employment_status', ''),
			"monthly_income": getattr(user, 'monthly_income', 0),
			"created_at": user.created_at.isoformat(),
			"updated_at": user.updated_at.isoformat()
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
				"avg_interest_rate": float(avg_interest_rate),
				"avg_credit_score": float(avg_credit_score)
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
		"upcoming_payments": upcoming_payments
	}
	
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

		# Delete associated documents
		UserDocument.objects.filter(
			user=request.user,
			metadata__contains={'loan_id': str(loan.pk)}
		).delete()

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


