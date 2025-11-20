from django.shortcuts import render, redirect
from django.http import JsonResponse
from django.contrib.auth import authenticate, login as auth_login, logout as auth_logout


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
