from django.http import HttpResponse, Http404, JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import authenticate, login as auth_login, logout as auth_logout
from django.contrib.auth.hashers import make_password
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.utils import timezone
from django.conf import settings
from django.core.mail import get_connection
from django.urls import reverse
from datetime import timedelta
import random
import string
import json
from .models import PendingRegistration, EmailVerification, User, VerificationAttempt, UserDocument, Device
from loans.models import Loan, LoanSchedule, InterestRateConfig
from notifications.models import Notification
from django.db.models import Sum, Max, Q, Avg, Count
from django.utils import timezone
import calendar
from .email_utils import send_verification_email, send_email_change_verification_email, send_two_factor_email
from django.contrib import messages
from logs.utils import log_activity
import phonenumbers
from phonenumbers import NumberParseException, PhoneNumberFormat


def login_page(request):
	"""Render the login page used as the authentication entry point."""
	return render(request, 'auth/login.html')


def ajax_login(request):
	"""Handle AJAX login requests.

	Expects POST form data: `email` and `password`.
	Returns JSON with `success` and `redirect` on success or `errors` on failure.
	"""
	if request.method != 'POST':
		return JsonResponse({'success': False, 'errors': 'Invalid request method'}, status=405)

	email = request.POST.get('email') or request.POST.get('username')
	password = request.POST.get('password') or request.POST.get('pass')

	if not email or not password:
		return JsonResponse({'success': False, 'errors': 'Email and password are required'}, status=400)

	user = authenticate(request, username=email, password=password)
	if user is None:
		# Log the failed login attempt (avoid storing passwords)
		try:
			from logs.utils import log_activity
			try:
				ip = request.META.get('HTTP_X_FORWARDED_FOR', '') or request.META.get('REMOTE_ADDR')
				if isinstance(ip, str) and ',' in ip:
					ip = ip.split(',')[0].strip()
			except Exception:
				ip = None
			log_activity(
				user=None,
				action='user_login_failed',
				description='Invalid credentials',
				metadata={'identifier': email},
				ip=ip,
			)
		except Exception:
			pass
		return JsonResponse({'success': False, 'errors': 'Invalid credentials'}, status=400)

	if not user.is_active:
		return JsonResponse({'success': False, 'errors': 'Account disabled'}, status=403)

	# Check if 2FA is enabled
	if user.two_factor_enabled:
		# Generate OTP and send to email
		verification_code = ''.join(random.choices(string.digits, k=6))
		
		# Create email verification token for 2FA
		token = ''.join(random.choices(string.ascii_letters + string.digits, k=64))
		EmailVerification.objects.create(
			token=token,
			verification_code=verification_code,
			token_type='two_factor',
			user=user,
			expires_at=timezone.now() + timedelta(minutes=10),  # 10 minutes for 2FA
		)
		
		# Send 2FA email
		try:
			send_two_factor_email(user, verification_code, request, async_send=(not settings.DEBUG))
		except Exception as e:
			if settings.DEBUG:
				print(f"Failed to send 2FA email: {e}")
			return JsonResponse({'success': False, 'errors': 'Failed to send verification code'}, status=500)
		
		# Store user ID in session for 2FA verification
		request.session['2fa_user_id'] = str(user.id)
		request.session['2fa_token'] = token
		
		# Check if this is an AJAX request
		if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
			return JsonResponse({
				'success': True, 
				'requires_2fa': True,
				'message': 'Please check your email for the verification code'
			})
		else:
			# Non-AJAX request, redirect to 2FA page
			return redirect('users:two_factor_verify')

	auth_login(request, user)

	# Decide redirect based on role/staff status
	redirect_url = '/dashboard'
	try:
		if getattr(user, 'is_staff', False) or getattr(user, 'is_superuser', False):
			redirect_url = '/system-admin/dashboard'
	except Exception:
		pass

	return JsonResponse({'success': True, 'redirect': redirect_url})


def dashboard(request):
	"""Render appropriate dashboard based on user role.

	- Admins/staff: use `systems_admins/dashboard.html`
	- Normal users: use `systems_users/dashboard.html`
	"""
	if not request.user.is_authenticated:
		return redirect('users:login')

	if getattr(request.user, 'is_staff', False) or getattr(request.user, 'is_superuser', False):
		template = 'systems_admins/dashboard.html'
		return render(request, template)

	# Build user dashboard context using available models
	user = request.user

	# Basic user info
	user_info = {
		'name': f"{user.first_name} {user.last_name}",
		'gamificationPoints': getattr(user, 'gamification_points', 0),
	}

	# Loans and stats
	loans_qs = Loan.objects.filter(user=user)
	total_borrowed = loans_qs.aggregate(total=Sum('amount'))['total'] or 0
	total_repaid = loans_qs.aggregate(total=Sum('amount_paid'))['total'] or 0

	# Compute a next payment (from LoanSchedule if present)
	today = timezone.now().date()
	next_schedule = LoanSchedule.objects.filter(loan__user=user, paid=False, due_date__gte=today).order_by('due_date').first()
	if next_schedule:
		next_payment_amount = float(getattr(next_schedule, 'payment_amount', next_schedule.total_due))
		next_payment_due = next_schedule.due_date
	else:
		# Fallback: next payment from an active loan's due_date
		next_loan = loans_qs.filter(remaining_balance__gt=0).order_by('due_date').first()
		if next_loan and next_loan.due_date:
			next_payment_amount = float(getattr(next_loan, 'weekly_payment', next_loan.remaining_balance))
			next_payment_due = next_loan.due_date
		else:
			next_payment_amount = 0
			next_payment_due = None

	# Payment history: group last paid schedules by month (simple aggregate)
	payment_history_qs = LoanSchedule.objects.filter(loan__user=user, paid=True).order_by('paid_at')
	payment_history_map = {}
	for s in payment_history_qs:
		month = s.paid_at.strftime('%b') if s.paid_at else s.due_date.strftime('%b') if s.due_date else 'Unknown'
		payment_history_map.setdefault(month, 0)
		payment_history_map[month] += float(s.payment_amount or s.total_due or 0)

	# Keep last 6 months sorted by calendar order if available
	payment_history = []
	if payment_history_map:
		months = list(payment_history_map.keys())
		for m in months:
			payment_history.append({'month': m, 'amount': payment_history_map[m]})

	# Credit score trend: use loan credit_score snapshots
	credit_scores = []
	for loan in loans_qs.order_by('applied_at')[:6]:
		credit_scores.append({'month': loan.applied_at.strftime('%b') if loan.applied_at else '', 'score': int(getattr(loan, 'credit_score', 0))})

	# Loans list serialization
	loans_list = []
	for loan in loans_qs:
		loans_list.append({
			'id': loan.pk,
			'amountBorrowed': float(loan.amount or 0),
			'amountPaid': float(loan.amount_paid or 0),
			'remainingBalance': float(loan.remaining_balance or 0),
			'durationWeeks': int(loan.original_duration_weeks or 0),
			'startDate': loan.applied_at.date() if loan.applied_at else None,
			'nextPaymentDue': loan.due_date,
		})

	# Transactions: we don't have a transactions model; provide schedules as transactions fallback
	transactions = []
	for s in LoanSchedule.objects.filter(loan__user=user).order_by('-created_at')[:10]:
		transactions.append({
			'id': getattr(s, 'pk', None),
			'type': 'Payment' if s.paid else 'Scheduled',
			'amount': float(s.payment_amount or s.total_due or 0),
			'date': s.paid_at.date() if s.paid_at else s.due_date,
		})

	# Notifications
	notifications = Notification.objects.filter(user=user).order_by('-created_at')[:5]
	notifications_list = [{'id': n.pk, 'title': getattr(n, 'type', 'Notice'), 'message': n.message, 'time': n.created_at} for n in notifications]

	context = {
		'now': timezone.now(),
		'user_data': {
			'user': {**user_info, 'creditScore': max((loan.credit_score for loan in loans_qs), default=0), 'nextPayment': next_payment_amount},
			'stats': {
				'totalBorrowed': float(total_borrowed),
				'totalRepaid': float(total_repaid),
			},
			'charts': {
				'paymentHistory': payment_history,
				'creditScoreTrend': credit_scores,
			},
			'loans': loans_list,
			'transactions': transactions,
			'notifications': notifications_list,
		}
	}

	template = 'systems_users/dashboard.html'
	return render(request, template, context)


def my_loans(request):
	"""Render the My Loans page for users."""
	if not request.user.is_authenticated:
		return redirect('users:login')

	user = request.user

	# Get all loans for the user
	loans_qs = Loan.objects.filter(user=user)

	# Calculate statistics
	total_loans = loans_qs.count()
	active_loans = loans_qs.filter(status__in=['active', 'approved']).count()
	pending_loans = loans_qs.filter(status='pending').count()
	completed_loans = loans_qs.filter(status='paid').count()
	overdue_loans = loans_qs.filter(status='overdue').count()

	total_borrowed = loans_qs.aggregate(total=Sum('amount'))['total'] or 0
	total_paid = loans_qs.aggregate(total=Sum('amount_paid'))['total'] or 0
	total_outstanding = total_borrowed - total_paid

	# Calculate averages
	avg_interest_rate = loans_qs.aggregate(avg=Sum('interest_rate') / total_loans)['avg'] or 0 if total_loans > 0 else 0
	avg_credit_score = loans_qs.aggregate(avg=Sum('credit_score') / total_loans)['avg'] or 0 if total_loans > 0 else 0
	average_loan_amount = total_borrowed / total_loans if total_loans > 0 else 0

	# Payment completion rate
	total_schedules = LoanSchedule.objects.filter(loan__user=user).count()
	paid_schedules = LoanSchedule.objects.filter(loan__user=user, paid=True).count()
	payment_completion_rate = (paid_schedules / total_schedules * 100) if total_schedules > 0 else 0

	# Total interest paid (simplified calculation)
	total_interest_paid = sum((loan.amount * loan.interest_rate / 100) for loan in loans_qs)

	# Build loans list with detailed information
	loans_list = []
	for loan in loans_qs:
		# Calculate progress
		total_repayment = loan.amount + (loan.amount * loan.interest_rate / 100)
		progress = (loan.amount_paid / total_repayment * 100) if total_repayment > 0 else 0

		# Get schedules
		schedules = LoanSchedule.objects.filter(loan=loan).order_by('due_date')
		schedules_data = []
		for schedule in schedules:
			schedules_data.append({
				'schedule_id': schedule.id,
				'due_date': schedule.due_date.isoformat() if schedule.due_date else None,
				'principal_due': float(schedule.principal_due or 0),
				'interest_due': float(schedule.interest_due or 0),
				'total_due': float(schedule.total_due or 0),
				'paid': schedule.paid,
				'paid_at': schedule.paid_at.isoformat() if schedule.paid_at else None,
			})

		loans_list.append({
			'loan_id': loan.id,
			'user_id': user.id,
			'branch': loan.branch or 'Main',
			'amount': float(loan.amount or 0),
			'interest_rate': float(loan.interest_rate or 0),
			'duration_weeks': int(loan.original_duration_weeks or 0),
			'duration_months': int((loan.original_duration_weeks or 0) / 4),
			'status': loan.status or 'pending',
			'applied_at': loan.applied_at.isoformat() if loan.applied_at else None,
			'approved_at': loan.approved_at.isoformat() if loan.approved_at else None,
			'closed_at': loan.closed_at.isoformat() if loan.closed_at else None,
			'monthly_payment': float(loan.weekly_payment * 4 if loan.weekly_payment else 0),
			'total_paid': float(loan.amount_paid or 0),
			'remaining_balance': float(loan.remaining_balance or 0),
			'next_payment_date': loan.due_date.isoformat() if loan.due_date else None,
			'payments_made': paid_schedules,
			'total_payments': total_schedules,
			'credit_score': int(loan.credit_score or 0),
			'total_repayment_due': float(total_repayment),
			'progress': int(progress),
			'schedules': schedules_data,
		})

	# Payment history for charts
	payment_history = []
	payment_schedules = LoanSchedule.objects.filter(loan__user=user, paid=True).order_by('-paid_at')[:10]
	for schedule in payment_schedules:
		payment_history.append({
			'date': schedule.paid_at.strftime('%b %d') if schedule.paid_at else 'Unknown',
			'amount': float(schedule.total_due or 0),
			'loan': f'Loan #{schedule.loan.id}',
			'branch': schedule.loan.branch or 'Main',
		})

	# Upcoming payments
	upcoming_payments = []
	today = timezone.now().date()
	upcoming_schedules = LoanSchedule.objects.filter(
		loan__user=user, 
		paid=False, 
		due_date__gte=today
	).order_by('due_date')[:5]

	for schedule in upcoming_schedules:
		days_until_due = (schedule.due_date - today).days if schedule.due_date else 0
		upcoming_payments.append({
			'schedule_id': schedule.id,
			'loan_id': schedule.loan.id,
			'branch': schedule.loan.branch or 'Main',
			'loan_status': schedule.loan.status or 'pending',
			'due_date': schedule.due_date.isoformat() if schedule.due_date else None,
			'principal_due': float(schedule.principal_due or 0),
			'interest_due': float(schedule.interest_due or 0),
			'total_due': float(schedule.total_due or 0),
			'days_until_due': days_until_due,
			'is_overdue': days_until_due < 0,
		})

	# Monthly trends for charts
	monthly_trends = []
	current_date = timezone.now()
	for i in range(6):
		month_date = current_date - timedelta(days=30*i)
		month_start = month_date.replace(day=1)
		month_end = (month_date.replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)
		
		month_payments = LoanSchedule.objects.filter(
			loan__user=user, 
			paid=True, 
			paid_at__gte=month_start, 
			paid_at__lte=month_end
		).aggregate(total=Sum('total_due'))['total'] or 0
		
		monthly_trends.append({
			'month': month_date.strftime('%b %Y'),
			'amount': float(month_payments),
			'count': LoanSchedule.objects.filter(
				loan__user=user, 
				paid=True, 
				paid_at__gte=month_start, 
				paid_at__lte=month_end
			).count(),
		})

	# Loan performance data
	loan_performance = []
	for loan in loans_qs[:5]:
		loan_performance.append({
			'loan': f'Loan #{loan.id}',
			'branch': loan.branch or 'Main',
			'status': loan.status or 'pending',
			'progress': int((loan.amount_paid / (loan.amount + (loan.amount * loan.interest_rate / 100)) * 100) if loan.amount > 0 else 0),
			'remaining': float(loan.remaining_balance or 0),
			'paid': float(loan.amount_paid or 0),
			'amount': float(loan.amount or 0),
		})

	context = {
		'now': timezone.now(),
		'user_data': {
			'statistics': {
				'summary': {
					'total_applied_loans': total_loans,
					'total_loans': total_loans,
					'active_loans': active_loans,
					'pending_loans': pending_loans,
					'completed_loans': completed_loans,
					'overdue_loans': overdue_loans,
					'total_borrowed': float(total_borrowed),
					'total_paid': float(total_paid),
					'total_outstanding': float(total_outstanding),
					'avg_interest_rate': float(avg_interest_rate),
					'avg_credit_score': float(avg_credit_score),
				},
				'charts': {
					'payment_history': payment_history,
					'loan_performance': loan_performance,
					'monthly_trends': monthly_trends,
					'branch_distribution': [],  # Can be added later if needed
				},
				'metrics': {
					'payment_completion_rate': float(payment_completion_rate),
					'average_loan_amount': float(average_loan_amount),
					'total_interest_paid': float(total_interest_paid),
					'active_loan_percentage': (active_loans / total_loans * 100) if total_loans > 0 else 0,
				},
			},
			'loans': loans_list,
			'payment_history': payment_history,
			'upcoming_payments': upcoming_payments,
		}
	}

	template = 'systems_users/my_loans.html'
	return render(request, template, context)


def personal_details(request):
	"""Render and handle the Personal Details page for users."""
	if not request.user.is_authenticated:
		return redirect('users:login')

	user = request.user

	if request.method == 'POST':
		# Handle profile update
		if 'update_profile' in request.POST:
			first_name = request.POST.get('first_name')
			last_name = request.POST.get('last_name')
			phone = request.POST.get('phone')
			
			# Basic validation
			if not all([first_name, last_name, phone]):
				messages.error(request, 'All fields are required.')
			else:
				# Update user details (excluding email which is handled separately)
				user.first_name = first_name
				user.last_name = last_name
				user.phone = phone
				user.save()
				messages.success(request, 'Profile updated successfully.')
				return redirect('users:personal_detail')
		
		# Handle document upload
		elif 'upload_document' in request.POST:
			document_type = request.POST.get('document_type')
			document_name = request.POST.get('document_name')
			document_file = request.FILES.get('document_file')
			
			if not all([document_type, document_name, document_file]):
				messages.error(request, 'All document fields are required.')
			else:
				# Validate file size (5MB limit)
				max_size = 5 * 1024 * 1024  # 5MB in bytes
				if document_file.size > max_size:
					messages.error(request, 'File size must be less than 5MB.')
				else:
					# Read file content
					file_content = document_file.read()
					
					# Create document record with file stored in database
					UserDocument.objects.create(
						user=user,
						document_type=document_type,
						document_name=document_name,
						file_data=file_content,
						file_name=document_file.name,
						file_size=document_file.size,
						content_type=document_file.content_type,
					)
					messages.success(request, 'Document uploaded successfully and is pending review.')
					return redirect('users:personal_detail')
		
		# Handle account deletion request
		elif 'delete_account' in request.POST:
			confirmation = request.POST.get('delete_confirmation')
			if confirmation == user.email:
				# Mark user as inactive instead of deleting
				user.is_active = False
				user.deleted_at = timezone.now()
				user.save()
				auth_logout(request)
				messages.success(request, 'Your account has been deactivated. You can contact support to reactivate it.')
				return redirect('users:login')
			else:
				messages.error(request, 'Please enter your email address correctly to confirm account deletion.')

	# Get user statistics for display
	loans_qs = Loan.objects.filter(user=user)
	total_loans = loans_qs.count()
	total_borrowed = loans_qs.aggregate(total=Sum('amount'))['total'] or 0
	total_paid = loans_qs.aggregate(total=Sum('amount_paid'))['total'] or 0
	
	# Calculate credit score (average from loans or default)
	credit_score = loans_qs.aggregate(avg=Sum('credit_score') / total_loans)['avg'] or 0 if total_loans > 0 else 0

	# Get user documents
	user_documents = UserDocument.objects.filter(user=user, is_active=True).order_by('-uploaded_at')
	
	# Get pending email change verifications
	pending_email_changes = EmailVerification.objects.filter(
		user=user,
		token_type='email_change',
		used=False,
		expires_at__gt=timezone.now()
	).order_by('-created_at')

	context = {
		'now': timezone.now(),
		'pending_email_change': request.session.get('pending_email_change'),
		'user_data': {
			'user': {
				'id': str(user.id),
				'first_name': user.first_name,
				'last_name': user.last_name,
				'email': user.email,
				'phone': user.phone,
				'id_number': user.id_number,
				'is_verified': user.is_verified,
				'gamification_points': user.gamification_points,
				'credit_score': int(credit_score),
				'date_joined': user.created_at.date() if user.created_at else None,
			},
			'stats': {
				'total_loans': total_loans,
				'total_borrowed': float(total_borrowed),
				'total_paid': float(total_paid),
			},
			'documents': [{
				'id': str(doc.id),
				'document_type': doc.get_document_type_display(),
				'document_name': doc.document_name,
				'file_url': f'/users/document/{doc.id}/download/' if doc.file_data else None,
				'file_size': doc.file_size,
				'status': doc.status,
				'uploaded_at': doc.uploaded_at,
				'rejection_reason': doc.rejection_reason,
			} for doc in user_documents],
			'pending_email_changes': [{
				'id': str(change.id),
				'created_at': change.created_at,
				'expires_at': change.expires_at,
				'metadata': change.metadata or {},
			} for change in pending_email_changes],
		}
	}

	template = 'systems_users/personal_details.html'
	return render(request, template, context)


def download_document(request, document_id):
	"""Serve a document file from the database."""
	if not request.user.is_authenticated:
		return redirect('users:login')
	
	try:
		document = get_object_or_404(UserDocument, id=document_id, user=request.user, is_active=True)
		
		if not document.file_data:
			raise Http404("Document file not found.")
		
		# Create HTTP response with file content
		response = HttpResponse(document.file_data, content_type=document.content_type or 'application/octet-stream')
		response['Content-Disposition'] = f'attachment; filename="{document.file_name}"'
		response['Content-Length'] = len(document.file_data)
		
		return response
		
	except UserDocument.DoesNotExist:
		raise Http404("Document not found.")


def logout_view(request):
	"""Log the user out and redirect to login page."""
	auth_logout(request)
	return redirect('users:login')


def account_settings(request):
	"""Render and handle the Account Settings page for users."""
	if not request.user.is_authenticated:
		return redirect('users:login')

	user = request.user

	if request.method == 'POST':
		# Handle password change
		if 'change_password' in request.POST:
			current_password = request.POST.get('current_password')
			new_password = request.POST.get('new_password')
			confirm_password = request.POST.get('confirm_password')
			
			if not all([current_password, new_password, confirm_password]):
				messages.error(request, 'All password fields are required.')
			elif not user.check_password(current_password):
				messages.error(request, 'Current password is incorrect.')
			elif new_password != confirm_password:
				messages.error(request, 'New passwords do not match.')
			elif len(new_password) < 8:
				messages.error(request, 'New password must be at least 8 characters.')
			else:
				user.set_password(new_password)
				user.save()
				messages.success(request, 'Password changed successfully.')
				return redirect('users:account_settings')
		
		# Handle email change initiation
		elif 'change_email' in request.POST:
			new_email = request.POST.get('new_email')
			
			if not new_email:
				messages.error(request, 'New email is required.')
			elif new_email == user.email:
				messages.error(request, 'New email must be different from current email.')
			elif User.objects.filter(email=new_email).exists():
				messages.error(request, 'This email is already registered.')
			else:
				# Generate 6-digit verification code
				verification_code = ''.join(random.choices(string.digits, k=6))
				
				# Create email change verification
				token = ''.join(random.choices(string.ascii_letters + string.digits, k=64))
				verification = EmailVerification.objects.create(
					token=token,
					verification_code=verification_code,
					token_type='email_change',
					user=user,
					expires_at=timezone.now() + timedelta(hours=24),
					metadata={'new_email': new_email}
				)
				send_email_change_verification_email(user, new_email, token, verification_code, request, async_send=(not settings.DEBUG))
				messages.success(request, f'Email change verification sent to {new_email}. Please check your email.')
				return redirect('users:account_settings')
		
		# Handle device revocation
		elif 'revoke_device' in request.POST:
			device_id = request.POST.get('device_id')
			try:
				device = Device.objects.get(id=device_id, user=user)
				device.delete()
				messages.success(request, 'Device access revoked successfully.')
			except Device.DoesNotExist:
				messages.error(request, 'Device not found.')
			return redirect('users:account_settings')
		
		# Handle 2FA enable
		elif 'enable_2fa' in request.POST:
			user.two_factor_enabled = True
			user.save()
			messages.success(request, 'Two-factor authentication has been enabled.')
			return redirect('users:account_settings')
		
		# Handle 2FA disable
		elif 'disable_2fa' in request.POST:
			user.two_factor_enabled = False
			user.save()
			messages.success(request, 'Two-factor authentication has been disabled.')
			return redirect('users:account_settings')

	# Get user devices
	user_devices = Device.objects.filter(user=user).order_by('-last_seen')
	
	# Get pending email changes
	pending_email_changes = EmailVerification.objects.filter(
		user=user,
		token_type='email_change',
		used=False,
		expires_at__gt=timezone.now()
	).order_by('-created_at')

	context = {
		'user_data': {
			'user': {
				'id': str(user.id),
				'first_name': user.first_name,
				'last_name': user.last_name,
				'email': user.email,
				'phone': user.phone,
				'id_number': user.id_number,
				'is_verified': user.is_verified,
				'two_factor_enabled': user.two_factor_enabled,
				'date_joined': user.created_at.date() if user.created_at else None,
			},
			'devices': [{
				'id': str(device.id),
				'device_name': device.device_name or 'Unknown Device',
				'device_type': device.device_type,
				'os': device.os,
				'browser': device.browser,
				'ip_address': device.ip_address,
				'last_seen': device.last_seen,
				'is_trusted': device.is_trusted,
			} for device in user_devices],
			'pending_email_changes': [{
				'id': str(change.id),
				'new_email': change.metadata.get('new_email') if change.metadata else None,
				'created_at': change.created_at,
				'expires_at': change.expires_at,
			} for change in pending_email_changes],
		}
	}

	template = 'systems_users/settings.html'
	return render(request, template, context)


def two_factor_verify(request):
	"""Handle 2FA verification after login."""
	if request.user.is_authenticated:
		return redirect('users:dashboard')
	
	if request.method == 'POST':
		verification_code = request.POST.get('verification_code')
		token = request.session.get('2fa_token')
		
		if not verification_code or not token:
			messages.error(request, 'Invalid verification attempt.')
			return render(request, 'auth/two_factor_verify.html')
		
		try:
			# Get the verification record
			verification = EmailVerification.objects.get(
				token=token,
				token_type='two_factor',
				used=False,
				expires_at__gt=timezone.now()
			)
			
			# Check the code
			if verification.verification_code == verification_code:
				# Mark as used
				verification.mark_used()
				
				# Get user and log them in
				user = verification.user
				auth_login(request, user)
				
				# Clear session
				del request.session['2fa_user_id']
				del request.session['2fa_token']
				
				# Decide redirect based on role/staff status
				redirect_url = '/dashboard'
				try:
					if getattr(user, 'is_staff', False) or getattr(user, 'is_superuser', False):
						redirect_url = '/system-admin/dashboard'
				except Exception:
					pass
				
				# Check if AJAX request
				if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
					return JsonResponse({'success': True, 'redirect': redirect_url})
				else:
					return redirect(redirect_url)
			else:
				# Check if AJAX
				if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
					return JsonResponse({'success': False, 'message': 'Invalid verification code.'}, status=400)
				else:
					messages.error(request, 'Invalid verification code.')
				
		except EmailVerification.DoesNotExist:
			# Check if AJAX
			if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
				return JsonResponse({'success': False, 'message': 'Verification code expired or invalid.'}, status=400)
			else:
				messages.error(request, 'Verification code expired or invalid.')
	
	return render(request, 'auth/two_factor_verify.html')


def signup_page(request):
	"""Render the signup page (client-side multi-step form)."""
	return render(request, 'auth/signup.html')


def ajax_signup(request):
	"""Handle AJAX signup requests.

	Expects POST form data: first_name, last_name, email, phone, national_id, password, confirm_password.
	Creates a PendingRegistration and sends verification email.
	Returns JSON with success or errors.
	"""
	if request.method != 'POST':
		return JsonResponse({'success': False, 'errors': 'Invalid request method'}, status=405)

	first_name = request.POST.get('first_name')
	last_name = request.POST.get('last_name')
	email = request.POST.get('email')
	phone = request.POST.get('phone')
	national_id = request.POST.get('national_id')
	password = request.POST.get('password')
	confirm_password = request.POST.get('confirm_password')

	# Basic validation
	if not all([first_name, last_name, email, phone, national_id, password, confirm_password]):
		return JsonResponse({'success': False, 'errors': 'All fields are required'}, status=400)

	if password != confirm_password:
		return JsonResponse({'success': False, 'errors': 'Passwords do not match'}, status=400)

	if len(password) < 8:
		return JsonResponse({'success': False, 'errors': 'Password must be at least 8 characters'}, status=400)
	# Validate phone number using phonenumbers and normalize to E.164
	try:
		default_region = getattr(settings, 'PHONENUMBER_DEFAULT_REGION', None)
		parsed = phonenumbers.parse(phone, default_region)
		if not phonenumbers.is_valid_number(parsed):
			return JsonResponse({'success': False, 'errors': 'The phone number entered is not valid.'}, status=400)
		normalized_phone = phonenumbers.format_number(parsed, PhoneNumberFormat.E164)
	except NumberParseException:
		# Helpful guidance: if server has no default region and user supplied a local number
		if (not phone or not phone.strip().startswith('+')) and getattr(settings, 'PHONENUMBER_DEFAULT_REGION', None) is None:
			return JsonResponse({'success': False, 'errors': 'Please include the country code (e.g. +256...) or set PHONENUMBER_DEFAULT_REGION in settings.'}, status=400)
		return JsonResponse({'success': False, 'errors': 'The phone number entered is not valid.'}, status=400)

	# Check if email or phone already exists
	if User.objects.filter(email=email).exists():
		return JsonResponse({'success': False, 'errors': 'Email already registered'}, status=400)

	if User.objects.filter(phone=normalized_phone).exists():
		return JsonResponse({'success': False, 'errors': 'Phone number already registered'}, status=400)

	if User.objects.filter(id_number=national_id).exists():
		return JsonResponse({'success': False, 'errors': 'National ID already registered'}, status=400)

	try:
		# Create pending registration
		pending = PendingRegistration.objects.create(
			first_name=first_name,
			last_name=last_name,
			email=email,
			phone=normalized_phone,
			id_number=national_id,
			password_hash=make_password(password),
			expires_at=timezone.now() + timedelta(hours=24)
		)

		# Log pending registration creation
		try:
			log_activity(
				user=None,
				action='pending_registration_created',
				obj=pending,
				description=f'Pending registration created for {email}',
				metadata={'email': email, 'phone': normalized_phone},
				ip=request.META.get('REMOTE_ADDR')
			)
		except Exception:
			pass

		# Generate 6-digit verification code
		verification_code = ''.join(random.choices(string.digits, k=6))

		# Create email verification token
		token = ''.join(random.choices(string.ascii_letters + string.digits, k=64))
		email_verification = EmailVerification.objects.create(
			token=token,
			verification_code=verification_code,
			token_type='email_verification',
			pending_registration=pending,
			expires_at=timezone.now() + timedelta(hours=24)
		)

		# Send verification email using helper (async when possible)
		try:
			# persist the rendered HTML into metadata for debugging/inspection
			# the helper will render the same template again when sending, but keeping
			# one copy here makes it easy to inspect what was sent during tests.
			meta = pending.metadata or {}
			meta['last_verification_code'] = verification_code
			meta['last_token'] = token
			pending.metadata = meta
			pending.save()

			# send asynchronously by default; sender will raise on failure if sync
			# In DEBUG mode send synchronously so any SMTP errors are visible during development.
			send_verification_email(pending=pending, token=token, verification_code=verification_code, request=request, async_send=(not settings.DEBUG))
		except Exception as e:
			# If sending fails, record debug info and return a nice message to client.
			try:
				meta = pending.metadata or {}
				meta['last_email_error'] = str(e)
				pending.metadata = meta
				pending.save()
			except Exception:
				pass
			return JsonResponse({'success': False, 'errors': 'Failed to send verification email. Please try again later.'}, status=500)

		# Store verification code in session or somewhere (for simplicity, we'll use the token)
		# Actually, since we have the code in email, we'll verify against the token

		return JsonResponse({'success': True, 'message': 'Verification email sent. Please check your email.'})

	except Exception as e:
		return JsonResponse({'success': False, 'errors': str(e)}, status=500)


def verify_email(request, token):
	"""Handle email verification via token link."""
	try:
		email_verification = EmailVerification.objects.get(
			token=token,
			token_type='email_verification',
			used=False,
			expires_at__gt=timezone.now()
		)
	except EmailVerification.DoesNotExist:
		return render(request, 'auth/verification_failed.html', {'error': 'Invalid or expired verification link.'})

	pending = email_verification.pending_registration
	if not pending or pending.processed:
		return render(request, 'auth/verification_failed.html', {'error': 'Registration already processed.'})

	# Create the user
	user = pending.create_user_object()
	email_verification.mark_used(by_user=user)

	# Log user registration via verification link
	try:
		log_activity(
			user=user,
			action='user_registered',
			obj=user,
			description='User verified and created via email verification',
			metadata={'source': 'email_verification'},
			ip=request.META.get('REMOTE_ADDR')
		)
	except Exception:
		pass

	# Send welcome email
	try:
		welcome_content = render_to_string('emails/welcome_email.html', {
			'first_name': user.first_name,
			'current_year': timezone.now().year
		})
		# Use same connection behavior for welcome email (silent failures)
		conn = get_connection(debug_level=1 if settings.DEBUG else 0)
		send_mail(
			subject='Welcome to Clemmoh Loans!',
			message='',
			html_message=welcome_content,
			from_email=settings.DEFAULT_FROM_EMAIL,
			recipient_list=[user.email],
			connection=conn,
			fail_silently=True
		)
	except:
		pass  # Don't fail if welcome email fails

	# Log the verification attempt
	VerificationAttempt.objects.create(
		user=user,
		attempt_type='email',
		identifier=user.email,
		ip_address=request.META.get('REMOTE_ADDR'),
		success=True
	)

	# Auto-login the user
	auth_login(request, user)

	return redirect('users:dashboard')


def ajax_verify_email_change_code(request):
	"""Handle AJAX email change verification code submission."""
	if not request.user.is_authenticated:
		return JsonResponse({'success': False, 'errors': 'Authentication required'}, status=401)

	if request.method != 'POST':
		return JsonResponse({'success': False, 'errors': 'Invalid request method'}, status=405)

	verification_code = request.POST.get('verification_code')
	if not verification_code:
		return JsonResponse({'success': False, 'errors': 'Verification code is required'}, status=400)

	try:
		# Find the most recent unused email change verification for this user
		email_verification = EmailVerification.objects.filter(
			user=request.user,
			token_type='email_change',
			used=False,
			expires_at__gt=timezone.now()
		).latest('created_at')

		# Check the verification code
		if email_verification.verification_code != verification_code:
			# Log failed attempt
			VerificationAttempt.objects.create(
				user=request.user,
				attempt_type='email',
				identifier=email_verification.metadata.get('new_email', ''),
				ip_address=request.META.get('REMOTE_ADDR'),
				success=False,
				failure_reason='Invalid verification code'
			)
			return JsonResponse({'success': False, 'errors': 'Invalid verification code'}, status=400)

		# Get the new details from metadata
		metadata = email_verification.metadata or {}
		new_email = metadata.get('new_email')
		new_first_name = metadata.get('new_first_name')
		new_last_name = metadata.get('new_last_name')
		new_phone = metadata.get('new_phone')

		if not new_email:
			return JsonResponse({'success': False, 'errors': 'Email change details not found'}, status=400)

		# Check if the new email is still available
		if User.objects.filter(email=new_email).exclude(id=request.user.id).exists():
			return JsonResponse({'success': False, 'errors': 'The new email address is no longer available'}, status=400)

		# Update user details
		request.user.email = new_email
		request.user.first_name = new_first_name or request.user.first_name
		request.user.last_name = new_last_name or request.user.last_name
		request.user.phone = new_phone or request.user.phone
		request.user.save()

		# Mark verification as used
		email_verification.mark_used(by_user=request.user)

		# Clear session
		if 'pending_email_change' in request.session:
			del request.session['pending_email_change']

		# Log the email change
		try:
			log_activity(
				user=request.user,
				action='email_changed',
				obj=request.user,
				description=f'User changed email from {request.user.email} to {new_email}',
				metadata={'old_email': request.user.email, 'new_email': new_email},
				ip=request.META.get('REMOTE_ADDR')
			)
		except Exception:
			pass

		# Log the verification attempt
		VerificationAttempt.objects.create(
			user=request.user,
			attempt_type='email',
			identifier=new_email,
			ip_address=request.META.get('REMOTE_ADDR'),
			success=True
		)

		return JsonResponse({'success': True, 'message': 'Email address updated successfully'})

	except EmailVerification.DoesNotExist:
		return JsonResponse({'success': False, 'errors': 'No valid verification request found'}, status=400)
	except Exception as e:
		return JsonResponse({'success': False, 'errors': str(e)}, status=500)


def ajax_resend_email_change_code(request):
	"""Handle AJAX request to resend email change verification code."""
	if not request.user.is_authenticated:
		return JsonResponse({'success': False, 'errors': 'Authentication required'}, status=401)

	if request.method != 'POST':
		return JsonResponse({'success': False, 'errors': 'Invalid request method'}, status=405)

	try:
		# Find the most recent unused email change verification for this user
		email_verification = EmailVerification.objects.filter(
			user=request.user,
			token_type='email_change',
			used=False,
			expires_at__gt=timezone.now()
		).latest('created_at')

		# Generate new verification code
		verification_code = ''.join(random.choices(string.digits, k=6))
		email_verification.verification_code = verification_code
		email_verification.expires_at = timezone.now() + timedelta(hours=24)
		email_verification.save()

		# Resend verification email
		send_email_change_verification_email(
			user=request.user,
			new_email=email_verification.metadata.get('new_email', ''),
			token=email_verification.token,
			verification_code=verification_code,
			request=request,
			async_send=(not settings.DEBUG)
		)

		return JsonResponse({'success': True, 'message': 'Verification code resent successfully'})

	except EmailVerification.DoesNotExist:
		return JsonResponse({'success': False, 'errors': 'No valid verification request found'}, status=400)
	except Exception as e:
		return JsonResponse({'success': False, 'errors': str(e)}, status=500)


def clear_pending_email_change(request):
	"""AJAX view to clear pending email change session variable."""
	if request.method == 'POST':
		if 'pending_email_change' in request.session:
			del request.session['pending_email_change']
	return JsonResponse({'success': True})


def initiate_email_change(request):
	"""AJAX view to initiate email change process."""
	if not request.user.is_authenticated:
		return JsonResponse({'success': False, 'errors': 'Authentication required'}, status=401)

	if request.method != 'POST':
		return JsonResponse({'success': False, 'errors': 'Invalid request method'}, status=405)

	try:
		data = json.loads(request.body)
		new_email = data.get('new_email', '').strip()
	except (json.JSONDecodeError, KeyError):
		return JsonResponse({'success': False, 'errors': 'Invalid request data'}, status=400)

	if not new_email:
		return JsonResponse({'success': False, 'errors': 'New email is required'}, status=400)

	if new_email == request.user.email:
		return JsonResponse({'success': False, 'errors': 'New email must be different from current email'}, status=400)

	# Check if email is already taken by another user
	if User.objects.filter(email=new_email).exclude(id=request.user.id).exists():
		return JsonResponse({'success': False, 'errors': 'Email is already in use by another account'}, status=400)

	try:
		# Generate 6-digit verification code
		verification_code = ''.join(random.choices(string.digits, k=6))

		# Create email verification token
		token = ''.join(random.choices(string.ascii_letters + string.digits, k=64))
		email_verification = EmailVerification.objects.create(
			token=token,
			verification_code=verification_code,
			token_type='email_change',
			user=request.user,
			expires_at=timezone.now() + timedelta(hours=24),
			metadata={'new_email': new_email}
		)

		# Send verification email to the NEW email address
		send_email_change_verification_email(
			user=request.user,
			new_email=new_email,
			token=token,
			verification_code=verification_code,
			request=request,
			async_send=(not settings.DEBUG)
		)

		# Store in session to show modal on next page load
		request.session['pending_email_change'] = new_email

		return JsonResponse({'success': True, 'message': 'Verification code sent to new email address'})

	except Exception as e:
		return JsonResponse({'success': False, 'errors': str(e)}, status=500)


def verify_email_change_code(request):
	"""AJAX view to verify email change with code."""
	if not request.user.is_authenticated:
		return JsonResponse({'success': False, 'errors': 'Authentication required'}, status=401)

	if request.method != 'POST':
		return JsonResponse({'success': False, 'errors': 'Invalid request method'}, status=405)

	try:
		data = json.loads(request.body)
		verification_code = data.get('verification_code', '').strip()
	except (json.JSONDecodeError, KeyError):
		return JsonResponse({'success': False, 'errors': 'Invalid request data'}, status=400)

	if not verification_code or len(verification_code) != 6:
		return JsonResponse({'success': False, 'errors': 'Invalid verification code'}, status=400)

	try:
		# Find the most recent pending email change verification for this user
		email_verification = EmailVerification.objects.filter(
			user=request.user,
			token_type='email_change',
			used=False,
			expires_at__gt=timezone.now()
		).latest('created_at')

		if email_verification.verification_code != verification_code:
			# Log failed attempt
			VerificationAttempt.objects.create(
				user=request.user,
				attempt_type='email',
				identifier=email_verification.metadata.get('new_email', ''),
				ip_address=request.META.get('REMOTE_ADDR'),
				success=False,
				failure_reason='Invalid verification code'
			)
			return JsonResponse({'success': False, 'errors': 'Invalid verification code'}, status=400)

		# Get the new email from metadata
		new_email = email_verification.metadata.get('new_email')
		if not new_email:
			return JsonResponse({'success': False, 'errors': 'Email change details not found'}, status=400)

		# Double-check email is still available
		if User.objects.filter(email=new_email).exclude(id=request.user.id).exists():
			return JsonResponse({'success': False, 'errors': 'Email address is no longer available'}, status=400)

		# Update user email
		old_email = request.user.email
		request.user.email = new_email
		request.user.save()

		# Mark verification as used
		email_verification.mark_used(by_user=request.user)

		# Log successful email change
		try:
			log_activity(
				user=request.user,
				action='email_changed',
				obj=request.user,
				description=f'User changed email from {old_email} to {new_email}',
				metadata={'old_email': old_email, 'new_email': new_email},
				ip=request.META.get('REMOTE_ADDR')
			)
		except Exception:
			pass

		# Log successful verification attempt
		VerificationAttempt.objects.create(
			user=request.user,
			attempt_type='email',
			identifier=new_email,
			ip_address=request.META.get('REMOTE_ADDR'),
			success=True
		)

		return JsonResponse({'success': True, 'message': 'Email address updated successfully'})

	except EmailVerification.DoesNotExist:
		return JsonResponse({'success': False, 'errors': 'No pending email change verification found'}, status=400)
	except Exception as e:
		return JsonResponse({'success': False, 'errors': str(e)}, status=500)


def resend_email_change_code(request):
	"""AJAX view to resend email change verification code."""
	if not request.user.is_authenticated:
		return JsonResponse({'success': False, 'errors': 'Authentication required'}, status=401)

	if request.method != 'POST':
		return JsonResponse({'success': False, 'errors': 'Invalid request method'}, status=405)

	try:
		# Find the most recent pending email change verification for this user
		email_verification = EmailVerification.objects.filter(
			user=request.user,
			token_type='email_change',
			used=False,
			expires_at__gt=timezone.now()
		).latest('created_at')

		new_email = email_verification.metadata.get('new_email')
		if not new_email:
			return JsonResponse({'success': False, 'errors': 'Email change details not found'}, status=400)

		# Generate new verification code
		verification_code = ''.join(random.choices(string.digits, k=6))
		token = ''.join(random.choices(string.ascii_letters + string.digits, k=64))

		# Update existing verification
		email_verification.verification_code = verification_code
		email_verification.token = token
		email_verification.expires_at = timezone.now() + timedelta(hours=24)
		email_verification.save()

		# Send verification email
		send_email_change_verification_email(
			user=request.user,
			new_email=new_email,
			token=token,
			verification_code=verification_code,
			request=request,
			async_send=(not settings.DEBUG)
		)

		return JsonResponse({'success': True, 'message': 'Verification code resent successfully'})

	except EmailVerification.DoesNotExist:
		return JsonResponse({'success': False, 'errors': 'No pending email change verification found'}, status=400)
	except Exception as e:
		return JsonResponse({'success': False, 'errors': str(e)}, status=500)


def verify_email_change(request, token):
	"""Handle email change verification via token link."""
	try:
		email_verification = EmailVerification.objects.get(
			token=token,
			token_type='email_change',
			used=False,
			expires_at__gt=timezone.now()
		)
	except EmailVerification.DoesNotExist:
		return render(request, 'auth/verification_failed.html', {'error': 'Invalid or expired verification link.'})

	user = email_verification.user
	if not user:
		return render(request, 'auth/verification_failed.html', {'error': 'User not found.'})

	# Get the new email and other details from metadata
	metadata = email_verification.metadata or {}
	new_email = metadata.get('new_email')
	new_first_name = metadata.get('new_first_name')
	new_last_name = metadata.get('new_last_name')
	new_phone = metadata.get('new_phone')

	if not new_email:
		return render(request, 'auth/verification_failed.html', {'error': 'Email change details not found.'})

	# Check if the new email is still available
	if User.objects.filter(email=new_email).exclude(id=user.id).exists():
		return render(request, 'auth/verification_failed.html', {'error': 'The new email address is no longer available.'})

	# Update user details
	user.email = new_email
	user.first_name = new_first_name or user.first_name
	user.last_name = new_last_name or user.last_name
	user.phone = new_phone or user.phone
	user.save()

	# Mark verification as used
	email_verification.mark_used(by_user=user)

	# Log the email change
	try:
		log_activity(
			user=user,
			action='email_changed',
			obj=user,
			description=f'User changed email from {user.email} to {new_email}',
			metadata={'old_email': user.email, 'new_email': new_email},
			ip=request.META.get('REMOTE_ADDR')
		)
	except Exception:
		pass

	# Log the verification attempt
	VerificationAttempt.objects.create(
		user=user,
		attempt_type='email',
		identifier=new_email,
		ip_address=request.META.get('REMOTE_ADDR'),
		success=True
	)

	# Show success message and redirect
	messages.success(request, 'Your email address has been successfully changed.')
	return redirect('users:personal_detail')


def ajax_verify_code(request):
	"""Handle AJAX verification code submission.

	Expects POST form data: email, code1, code2, code3, code4, code5, code6
	"""
	if request.method != 'POST':
		return JsonResponse({'success': False, 'errors': 'Invalid request method'}, status=405)

	email = request.POST.get('email')
	code_parts = [request.POST.get(f'code{i}') for i in range(1, 7)]
	verification_code = ''.join(code_parts)

	if not email or not all(code_parts):
		return JsonResponse({'success': False, 'errors': 'Email and verification code are required'}, status=400)

	# Select the most recent matching, unused verification record.
	email_verification = EmailVerification.objects.filter(
		pending_registration__email=email,
		token_type='email_verification',
		used=False,
		expires_at__gt=timezone.now()
	).order_by('-created_at').first()

	if not email_verification:
		return JsonResponse({'success': False, 'errors': 'Invalid or expired verification code'}, status=400)

	# Trim any whitespace and compare explicitly
	submitted_code = (verification_code or '').strip()
	if email_verification.verification_code != submitted_code:
		email_verification.attempts = (email_verification.attempts or 0) + 1
		email_verification.save()
		if email_verification.attempts >= 3:
			return JsonResponse({'success': False, 'errors': 'Too many failed attempts. Please request a new code.'}, status=400)
		return JsonResponse({'success': False, 'errors': 'Invalid verification code'}, status=400)

	pending = email_verification.pending_registration
	if not pending or pending.processed:
		return JsonResponse({'success': False, 'errors': 'Registration already processed'}, status=400)

	# Create the user
	user = pending.create_user_object()
	email_verification.mark_used(by_user=user)

	# Log user registration via OTP verification
	try:
		log_activity(
			user=user,
			action='user_registered',
			obj=user,
			description='User verified and created via OTP',
			metadata={'source': 'otp_verification'},
			ip=request.META.get('REMOTE_ADDR')
		)
	except Exception:
		pass

	# Send welcome email
	try:
		welcome_content = render_to_string('emails/welcome_email.html', {
			'first_name': user.first_name,
			'current_year': timezone.now().year
		})
		send_mail(
			subject='Welcome to Clemmoh Loans!',
			message='',
			html_message=welcome_content,
			from_email=None,
			recipient_list=[user.email],
			fail_silently=True
		)
	except:
		pass

	# Log the verification attempt
	VerificationAttempt.objects.create(
		user=user,
		attempt_type='otp',
		identifier=user.email,
		ip_address=request.META.get('REMOTE_ADDR'),
		success=True
	)

	# Auto-login the user
	auth_login(request, user)

	return JsonResponse({'success': True, 'redirect': reverse('users:dashboard')})


def ajax_resend_verification(request):
	"""Handle AJAX requests to resend verification email.

	Expects POST with `email`.
	"""
	if request.method != 'POST':
		return JsonResponse({'success': False, 'errors': 'Invalid request method'}, status=405)

	email = request.POST.get('email')
	if not email:
		return JsonResponse({'success': False, 'errors': 'Email is required'}, status=400)

	try:
		pending = PendingRegistration.objects.filter(email=email, processed=False, expires_at__gt=timezone.now()).order_by('-created_at').first()
		if not pending:
			return JsonResponse({'success': False, 'errors': 'No pending registration found or it has expired.'}, status=400)

		# generate fresh code/token and persist
		verification_code = ''.join(random.choices(string.digits, k=6))
		token = ''.join(random.choices(string.ascii_letters + string.digits, k=64))
		email_verification = EmailVerification.objects.create(
			token=token,
			verification_code=verification_code,
			token_type='email_verification',
			pending_registration=pending,
			expires_at=timezone.now() + timedelta(hours=24)
		)

		# update pending metadata and send
		try:
			meta = pending.metadata or {}
			meta['last_verification_code'] = verification_code
			meta['last_token'] = token
			pending.metadata = meta
			pending.save()
		except Exception:
			pass

		try:
			send_verification_email(pending=pending, token=token, verification_code=verification_code, request=request, async_send=(not settings.DEBUG))
		except Exception:
			return JsonResponse({'success': False, 'errors': 'Failed to resend verification email. Please try again later.'}, status=500)

		return JsonResponse({'success': True, 'message': 'Verification email resent.'})

	except Exception as e:
		return JsonResponse({'success': False, 'errors': str(e)}, status=500)


def forgot_password_page(request):
	"""Render the forgot-password page (client-side demo)."""
	return render(request, 'auth/forgot_password.html')


def landing_page(request):
	"""Render the public landing page."""
	return render(request, 'landing/index.html')


def blog_page(request):
	"""Render the blog listing page (landing/blog.html)."""
	return render(request, 'landing/blog.html')


def blog_details_page(request):
	"""Render a blog details page (landing/blog-details.html)."""
	return render(request, 'landing/blog-details.html')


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


def apply_loan(request):
	"""Render the loan application page for users and handle form submission."""
	if not request.user.is_authenticated:
		return redirect('users:login')
	
	# Get branches for the form
	from .models import Branch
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
			from loans.services.loan_calculator import LoanCalculator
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
					UserDocument.objects.create(
						user=request.user,
						document_type=doc_type,
						document_name=uploaded_file.name,
						file_data=file_content,
						file_name=uploaded_file.name,
						file_size=uploaded_file.size,
						content_type=uploaded_file.content_type,
						status='pending',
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
