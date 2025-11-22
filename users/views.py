from django.shortcuts import render, redirect
from django.http import JsonResponse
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
from .models import PendingRegistration, EmailVerification, User, VerificationAttempt
from .email_utils import send_verification_email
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
	else:
		template = 'systems_users/dashboard.html'

	return render(request, template)


def logout_view(request):
	"""Log the user out and redirect to login page."""
	auth_logout(request)
	return redirect('users:login')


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
