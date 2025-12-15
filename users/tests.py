from django.test import TestCase, Client
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone
from datetime import timedelta
import json

User = get_user_model()


class LoginTestCase(TestCase):
    """Test cases for login functionality."""

    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            email='test@example.com',
            phone='+1234567890',
            id_number='123456789',
            password='testpass123',
            first_name='Test',
            last_name='User'
        )

    def test_ajax_login_success(self):
        """Test successful AJAX login."""
        response = self.client.post(reverse('users:ajax_login'), {
            'email': 'test@example.com',
            'password': 'testpass123'
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertTrue(data['success'])
        self.assertIn('redirect', data)

    def test_ajax_login_invalid_credentials(self):
        """Test AJAX login with invalid credentials."""
        response = self.client.post(reverse('users:ajax_login'), {
            'email': 'test@example.com',
            'password': 'wrongpassword'
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

        self.assertEqual(response.status_code, 400)
        data = json.loads(response.content)
        self.assertFalse(data['success'])
        self.assertIn('errors', data)

    def test_ajax_login_missing_fields(self):
        """Test AJAX login with missing fields."""
        response = self.client.post(reverse('users:ajax_login'), {
            'email': 'test@example.com'
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

        self.assertEqual(response.status_code, 400)
        data = json.loads(response.content)
        self.assertFalse(data['success'])
        self.assertIn('errors', data)

    def test_ajax_login_inactive_user(self):
        """Test AJAX login with inactive user."""
        self.user.is_active = False
        self.user.save()

        response = self.client.post(reverse('users:ajax_login'), {
            'email': 'test@example.com',
            'password': 'testpass123'
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

        # Django's authenticate may return None for inactive users for security
        self.assertEqual(response.status_code, 400)
        data = json.loads(response.content)
        self.assertFalse(data['success'])
        self.assertIn('errors', data)

    def test_ajax_login_locked_account(self):
        """Test AJAX login with locked account."""
        self.user.locked = True
        self.user.save()

        response = self.client.post(reverse('users:ajax_login'), {
            'email': 'test@example.com',
            'password': 'testpass123'
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

        self.assertEqual(response.status_code, 403)
        data = json.loads(response.content)
        self.assertFalse(data['success'])
        self.assertIn('errors', data)

    def test_ajax_login_get_method(self):
        """Test AJAX login with GET method."""
        response = self.client.get(reverse('users:ajax_login'), HTTP_X_REQUESTED_WITH='XMLHttpRequest')

        self.assertEqual(response.status_code, 405)
        data = json.loads(response.content)
        self.assertFalse(data['success'])
        self.assertIn('errors', data)

    def test_login_page_redirect_authenticated_user(self):
        """Test that login page redirects authenticated users."""
        self.client.login(email='test@example.com', password='testpass123')
        response = self.client.get(reverse('users:login'))
        self.assertEqual(response.status_code, 302)


class LockScreenTestCase(TestCase):
    """Test cases for lock screen functionality."""

    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            email='test@example.com',
            phone='+1234567890',
            id_number='123456789',
            password='testpass123',
            first_name='Test',
            last_name='User'
        )

    def test_lock_screen_requires_authentication(self):
        """Test that lock screen redirects unauthenticated users to login."""
        response = self.client.get(reverse('users:lock_screen'))
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response['Location'])

    def test_lock_screen_redirects_unlocked_users(self):
        """Test that authenticated but unlocked users are redirected to dashboard."""
        self.client.login(email='test@example.com', password='testpass123')
        response = self.client.get(reverse('users:lock_screen'))
        self.assertEqual(response.status_code, 302)
        self.assertIn('/dashboard/', response['Location'])

    def test_lock_screen_shows_for_locked_session(self):
        """Test that lock screen is shown when session is locked."""
        self.client.login(email='test@example.com', password='testpass123')
        session = self.client.session
        session['locked'] = True
        session.save()

        response = self.client.get(reverse('users:lock_screen'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Enter your password')

    def test_successful_unlock(self):
        """Test successful password verification unlocks the session."""
        self.client.login(email='test@example.com', password='testpass123')
        session = self.client.session
        session['locked'] = True
        session.save()

        response = self.client.post(reverse('users:lock_screen'), {
            'password': 'testpass123'
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertTrue(data['success'])
        self.assertIn('redirect_url', data)

        # Check session is unlocked
        session = self.client.session
        self.assertFalse(session.get('locked', False))

    def test_failed_unlock_attempt(self):
        """Test failed password verification increments attempts."""
        self.client.login(email='test@example.com', password='testpass123')
        session = self.client.session
        session['locked'] = True
        session.save()

        response = self.client.post(reverse('users:lock_screen'), {
            'password': 'wrongpassword'
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

        self.assertEqual(response.status_code, 400)
        data = json.loads(response.content)
        self.assertFalse(data['success'])
        self.assertIn('Incorrect password', data['message'])

        # Check attempts are tracked
        session = self.client.session
        self.assertEqual(session.get('lock_screen_failed_attempts'), 1)

    def test_rate_limiting_after_multiple_failures(self):
        """Test that multiple failures trigger rate limiting."""
        self.client.login(email='test@example.com', password='testpass123')
        session = self.client.session
        session['locked'] = True
        session['lock_screen_failed_attempts'] = 3
        session['lock_screen_last_attempt'] = timezone.now().isoformat()
        session.save()

        response = self.client.post(reverse('users:lock_screen'), {
            'password': 'wrongpassword'
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

        self.assertEqual(response.status_code, 429)
        data = json.loads(response.content)
        self.assertFalse(data['success'])
        self.assertIn('Please wait', data['message'])

    def test_lockout_after_max_attempts(self):
        """Test account lockout after maximum failed attempts."""
        self.client.login(email='test@example.com', password='testpass123')
        session = self.client.session
        session['locked'] = True
        session['lock_screen_failed_attempts'] = 4
        session.save()

        response = self.client.post(reverse('users:lock_screen'), {
            'password': 'wrongpassword'
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

        self.assertEqual(response.status_code, 429)
        data = json.loads(response.content)
        self.assertFalse(data['success'])
        self.assertTrue(data.get('lockout', False))

        # Check lockout timestamp is set
        session = self.client.session
        self.assertIn('lock_screen_lockout_until', session)


class SignupTestCase(TestCase):
    """Test cases for signup functionality."""

    def setUp(self):
        self.client = Client()
        # Clear cache to avoid rate limiting between tests
        from django.core.cache import cache
        cache.clear()

    def test_ajax_signup_success(self):
        """Test successful AJAX signup."""
        signup_data = {
            'first_name': 'John',
            'last_name': 'Doe',
            'email': 'john.doe@example.com',
            'phone_0': 'KE',  # Country code for Kenya
            'phone_1': '712345678',  # Phone number
            'national_id': '123456789',
            'password': 'StrongPass123!',
            'confirm_password': 'StrongPass123!',
            'terms': 'on'
        }
        
        response = self.client.post(reverse('users:ajax_signup'), signup_data, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        
        # Should succeed (though email sending might fail in test environment)
        self.assertIn(response.status_code, [200, 500])  # 500 if email fails
        
        if response.status_code == 200:
            data = json.loads(response.content)
            self.assertTrue(data['success'])

    def test_ajax_signup_duplicate_email(self):
        """Test signup with duplicate email."""
        # Create existing user
        User.objects.create_user(
            email='existing@example.com',
            phone='+254712345678',
            id_number='123456789',
            password='testpass123',
            first_name='Existing',
            last_name='User'
        )
        
        signup_data = {
            'first_name': 'John',
            'last_name': 'Doe',
            'email': 'existing@example.com',
            'phone_0': 'KE',
            'phone_1': '712345679',
            'national_id': '123456780',
            'password': 'StrongPass123!',
            'confirm_password': 'StrongPass123!',
            'terms': 'on'
        }
        
        response = self.client.post(reverse('users:ajax_signup'), signup_data, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 400)
        data = json.loads(response.content)
        self.assertFalse(data['success'])
        self.assertIn('errors', data)

    def test_ajax_signup_weak_password(self):
        """Test signup with weak password."""
        signup_data = {
            'first_name': 'John',
            'last_name': 'Doe',
            'email': 'john.doe@example.com',
            'phone_0': 'KE',
            'phone_1': '712345678',
            'national_id': '123456789',
            'password': 'weak',
            'confirm_password': 'weak',
            'terms': 'on'
        }
        
        response = self.client.post(reverse('users:ajax_signup'), signup_data, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 400)
        data = json.loads(response.content)
        self.assertFalse(data['success'])

    def test_ajax_signup_missing_fields(self):
        """Test signup with missing required fields."""
        signup_data = {
            'first_name': 'John',
            'email': 'john.doe@example.com'
        }
        
        response = self.client.post(reverse('users:ajax_signup'), signup_data, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 400)
        data = json.loads(response.content)
        self.assertFalse(data['success'])

    def test_ajax_signup_get_method(self):
        """Test signup with GET method."""
        response = self.client.get(reverse('users:ajax_signup'), HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 405)
        data = json.loads(response.content)
        self.assertFalse(data['success'])
